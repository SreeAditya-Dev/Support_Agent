"""Offline unit tests for Week-2 ingestion + hybrid retrieval helpers.

No network, no database: parsing, cleaning, chunking, the MIME/URL guard rails
and the RRF math are all pure functions. DB-backed behaviour lives in
`tests/test_kb_db.py` (gated by `RUN_DB_TESTS=1`).
"""

from __future__ import annotations

import pymupdf
import pytest

from app.domain.schemas import KbSourceType
from app.services.ingestion import (
    MAX_CHUNK_TOKENS,
    MAX_UPLOAD_BYTES,
    IngestionError,
    SourceTooLargeError,
    UnsafeUrlError,
    UnsupportedSourceError,
    chunk_text,
    content_hash,
    detect_source_type,
    estimate_tokens,
    extract_text,
    normalize_text,
    parse_html,
    validate_public_url,
)
from app.services.retrieval import (
    apply_document_cap,
    build_tsquery,
    rrf_fuse,
)

SAMPLE_MD = """# Billing

Refund window is 30 days. Customers in the EU have 14 days by law.

## Partial refunds

Partial refunds are allowed when one item is defective.

# Shipping

Orders ship within two business days.
"""


# --------------------------------------------------------------------------- #
# cleaning + chunking
# --------------------------------------------------------------------------- #
def test_normalize_text_collapses_whitespace_but_keeps_code() -> None:
    raw = "a   b\r\n\r\n\r\n\r\n```\nif  x:   return 1\n```\ntrailing   \n"
    cleaned = normalize_text(raw)
    assert "a b" in cleaned
    assert "\n\n\n" not in cleaned
    assert "if  x:   return 1" in cleaned  # fenced code keeps its spacing
    assert "trailing\n" in cleaned or cleaned.endswith("trailing")


def test_normalize_text_strips_zero_width_and_nbsp() -> None:
    assert normalize_text("he\u200bllo\u00a0world") == "hello world"


def test_estimate_tokens_is_four_chars_per_token() -> None:
    assert estimate_tokens("x" * 2800) == 700
    assert estimate_tokens("") == 1


def test_chunk_text_is_heading_aware_and_keeps_section_paths() -> None:
    chunks = chunk_text(SAMPLE_MD)

    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))
    assert [chunk.section_path for chunk in chunks] == [
        "Billing",
        "Billing > Partial refunds",
        "Shipping",
    ]
    assert "30 days" in chunks[0].text
    assert all(chunk.token_count > 0 for chunk in chunks)


def test_chunk_text_is_deterministic() -> None:
    first = chunk_text(SAMPLE_MD)
    second = chunk_text(SAMPLE_MD)

    assert [(c.index, c.text, c.section_path) for c in first] == [
        (c.index, c.text, c.section_path) for c in second
    ]


def test_chunk_text_respects_the_token_budget() -> None:
    long_text = "# Long\n\n" + " ".join(
        f"Sentence {i} discusses invoices, refunds and billing in detail." for i in range(300)
    )

    chunks = chunk_text(long_text)

    assert len(chunks) > 1
    assert all(len(chunk.text) <= MAX_CHUNK_TOKENS * 4 for chunk in chunks)
    assert all(chunk.token_count <= MAX_CHUNK_TOKENS for chunk in chunks)


def test_chunk_text_overlaps_consecutive_chunks() -> None:
    long_text = "# Long\n\n" + " ".join(
        f"Item {i} is a distinct sentence about refunds." for i in range(400)
    )

    chunks = chunk_text(long_text)
    assert len(chunks) > 2

    # The second chunk must begin with text carried over from the first, so a
    # fact split across the boundary is still visible to either chunk.
    first_words = set(chunks[0].text.split())
    assert set(chunks[1].text.split()[:5]) <= first_words


def test_chunk_text_keeps_fenced_code_and_bullets_intact() -> None:
    text = "# Runbook\n\n- first step\n- second step\n\n```\nretry: 3\n```\n"
    chunks = chunk_text(text)

    assert len(chunks) == 1
    assert "- first step" in chunks[0].text
    assert "```" in chunks[0].text
    assert "retry: 3" in chunks[0].text


def test_chunk_text_falls_back_to_the_default_section() -> None:
    chunks = chunk_text("No headings at all, just prose about refunds.", default_section="Policy")

    assert chunks[0].section_path == "Policy"


def test_chunk_text_rejects_absurd_overlap() -> None:
    with pytest.raises(ValueError):
        chunk_text("text", overlap_ratio=0.9)


def test_chunk_text_without_overlap_never_duplicates_text() -> None:
    long_text = "# Long\n\n" + " ".join(
        f"Statement {i} covers a different refunding rule." for i in range(500)
    )

    chunks = chunk_text(long_text, overlap_ratio=0.0)
    assert len(chunks) > 1

    # With zero overlap the windows are disjoint: the first token of chunk n+1
    # must not already appear at the end of chunk n.
    for previous, current in zip(chunks, chunks[1:], strict=False):
        assert current.text.split()[0] not in previous.text.split()[-3:]


def test_content_hash_ignores_formatting_noise() -> None:
    assert content_hash("hello   world\n\n") == content_hash("hello world")
    assert content_hash("hello") != content_hash("hello!")


# --------------------------------------------------------------------------- #
# HTML
# --------------------------------------------------------------------------- #
HTML = """<html><head><title>Refund Policy</title><style>p{color:red}</style></head>
<body>
  <nav>Home | Docs | Login</nav>
  <header>Acme Support</header>
  <h1>Refund Policy</h1>
  <p>Refunds are processed within 5 business days.</p>
  <pre><code>curl -X POST /refunds</code></pre>
  <h2>EU rules</h2>
  <ul><li>14 days</li><li>proof &amp; receipt</li></ul>
  <script>alert('should not appear')</script>
  <footer>&copy; 2026 Acme</footer>
</body></html>"""


def test_parse_html_extracts_title_and_keeps_meaningful_structure() -> None:
    text, title = parse_html(HTML)

    assert title == "Refund Policy"
    assert "# Refund Policy" in text
    assert "## EU rules" in text
    assert "5 business days" in text
    assert "curl -X POST /refunds" in text  # code preserved
    assert "- 14 days" in text  # bullets preserved
    assert "proof & receipt" in text  # entities decoded


def test_parse_html_drops_boilerplate() -> None:
    text, _ = parse_html(HTML)

    for boilerplate in ("Home | Docs", "Acme Support", "should not appear", "2026 Acme"):
        assert boilerplate not in text


def test_html_headings_drive_section_paths() -> None:
    text, title = parse_html(HTML)
    chunks = chunk_text(text, default_section=title)

    assert {chunk.section_path for chunk in chunks} == {
        title,
        f"{title} > EU rules",
    }


# --------------------------------------------------------------------------- #
# source detection + extraction
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("filename", "content_type", "expected"),
    [
        ("policy.pdf", "application/pdf", KbSourceType.pdf),
        ("policy.md", "text/markdown", KbSourceType.markdown),
        ("policy.md", "application/octet-stream", KbSourceType.markdown),
        ("notes.txt", "text/plain; charset=utf-8", KbSourceType.text),
        ("page.html", "text/html", KbSourceType.html),
        ("page.xhtml", None, KbSourceType.html),
        ("README", "text/x-markdown", KbSourceType.markdown),
    ],
)
def test_detect_source_type_allowlist(
    filename: str, content_type: str | None, expected: KbSourceType
) -> None:
    assert detect_source_type(filename, content_type) is expected


@pytest.mark.parametrize(
    ("filename", "content_type"),
    [
        ("malware.exe", "application/x-msdownload"),
        ("archive.zip", "application/zip"),
        ("payload", "application/octet-stream"),
        ("image.png", "image/png"),
        ("noext", None),
    ],
)
def test_detect_source_type_rejects_everything_else(
    filename: str, content_type: str | None
) -> None:
    with pytest.raises(UnsupportedSourceError):
        detect_source_type(filename, content_type)


def test_extract_text_marks_pdf_and_rejects_fake_pdf() -> None:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Refund window is 30 days for EU customers.")
    payload = document.tobytes()
    document.close()

    text, _ = extract_text(payload, KbSourceType.pdf)
    assert "Refund window is 30 days" in text

    with pytest.raises(UnsupportedSourceError):
        extract_text(b"not really a pdf", KbSourceType.pdf)


def test_extract_text_decodes_cp1252_markdown() -> None:
    # cp1252 bytes for "café policy" must not blow up ingestion.
    text, _ = extract_text("caf\u00e9 policy".encode("cp1252"), KbSourceType.markdown)
    assert "caf" in text


def test_extract_text_rejects_oversized_sources() -> None:
    with pytest.raises(SourceTooLargeError):
        extract_text(b"x" * (MAX_UPLOAD_BYTES + 1), KbSourceType.text)


# --------------------------------------------------------------------------- #
# SSRF guard
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/admin",
        "http://LOCALHOST:8000/",
        "http://127.0.0.1/",
        "http://10.1.2.3/",
        "http://192.168.1.10/",
        "http://172.16.0.5/",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/",
        "http://[::1]/",
        "http://[fe80::1]/",
        "http://metadata.google.internal/",
        "http://redis.internal/",
        "http://printer.local/",
        "file:///etc/passwd",
        "ftp://example.com/policy",
        "gopher://example.com/",
        "http://user:secret@example.com/",
        "http:///nohost",
    ],
)
def test_validate_public_url_blocks_private_and_non_http_targets(url: str) -> None:
    with pytest.raises(UnsafeUrlError):
        validate_public_url(url)


def test_validate_public_url_allows_a_public_host() -> None:
    validate_public_url("https://docs.example.com/guide", resolver=lambda _: ["93.184.216.34"])


def test_validate_public_url_rejects_a_host_that_resolves_privately() -> None:
    with pytest.raises(UnsafeUrlError):
        validate_public_url(
            "https://rebind.example.com/", resolver=lambda _: ["93.184.216.34", "127.0.0.1"]
        )


def test_validate_public_url_rejects_unresolvable_hosts() -> None:
    def refuse(_: str) -> list[str]:
        raise OSError("no such host")

    with pytest.raises(UnsafeUrlError):
        validate_public_url("https://nowhere.example/", resolver=refuse)


def test_validate_public_url_allows_a_public_ip_literal() -> None:
    validate_public_url("http://93.184.216.34/")  # no DNS lookup needed


def test_validate_public_url_rejects_ipv4_mapped_loopback() -> None:
    with pytest.raises(UnsafeUrlError):
        validate_public_url("http://[::ffff:127.0.0.1]/")


# --------------------------------------------------------------------------- #
# retrieval helpers
# --------------------------------------------------------------------------- #
def test_build_tsquery_lowercases_and_sanitizes() -> None:
    query = build_tsquery("Why was I charged TWICE for invoice #123? (refund!)")

    assert query is not None
    assert "charged" in query
    assert "twice" in query
    assert "123" in query
    assert " | " in query  # OR semantics, never AND
    for operator in ("&", "!", "(", ")", ":", "*"):
        assert operator not in query


def test_build_tsquery_returns_none_when_there_is_nothing_to_search() -> None:
    assert build_tsquery("!!! ??? ...") is None
    assert build_tsquery("   ") is None


def test_build_tsquery_caps_the_term_count() -> None:
    query = build_tsquery(" ".join(f"term{i}" for i in range(200)))

    assert query is not None
    assert len(query.split(" | ")) <= 32


def test_rrf_fuse_prefers_agreement_between_retrievers() -> None:
    vector = ["a", "b", "c"]
    text = ["b", "d"]

    fused = rrf_fuse([vector, text], k=60)

    assert fused[0][0] == "b"  # present in both lists -> highest score
    assert [doc_id for doc_id, _ in fused] == ["b", "a", "d", "c"]
    assert fused[0][1] == pytest.approx(1 / 62 + 1 / 61)


def test_rrf_fuse_handles_one_empty_list_and_limits() -> None:
    assert rrf_fuse([["a", "b"], []]) == [
        ("a", pytest.approx(1 / 61)),
        ("b", pytest.approx(1 / 62)),
    ]
    assert len(rrf_fuse([["a", "b", "c"]], limit=2)) == 2


def test_apply_document_cap_limits_chunks_per_document() -> None:
    from uuid import uuid4

    doc_a, doc_b = uuid4(), uuid4()
    chunks = [uuid4() for _ in range(5)]
    document_ids = {
        chunks[0]: doc_a,
        chunks[1]: doc_a,
        chunks[2]: doc_a,
        chunks[3]: doc_b,
        chunks[4]: doc_b,
    }
    ranked = [(chunk, 1.0 / index) for index, chunk in enumerate(chunks, start=1)]

    kept = apply_document_cap(ranked, document_ids, max_per_document=2)

    assert [chunk for chunk, _ in kept] == [chunks[0], chunks[1], chunks[3], chunks[4]]


def test_ingestion_error_is_the_common_base() -> None:
    for error in (UnsupportedSourceError, SourceTooLargeError, UnsafeUrlError):
        assert issubclass(error, IngestionError)
