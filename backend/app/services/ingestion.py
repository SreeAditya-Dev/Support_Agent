"""Knowledge-base ingestion: parse → clean → chunk → embed → persist.

Pipeline (PLAN §6.1):

1. **Source** — multipart upload (PDF/MD/TXT/HTML), URL fetch, or JSON paste.
2. **Parse** — `pymupdf` for PDF; stdlib `HTMLParser` for HTML (no bs4 dep);
   markdown/plain text are decoded and normalized.
3. **Clean** — strip nav/boilerplate, keep headings and fenced code, normalize
   whitespace and line endings.
4. **Chunk** — heading-aware, ~700 tokens (~4 chars/token), 12% overlap, each
   chunk carrying its `section_path` (e.g. ``Billing > Refunds``).
5. **Embed** — the configured `EmbeddingProvider` with `input_type="passage"`
   (never `"query"` when indexing).
6. **Persist** — `kb_documents` row (`pending` → `ready`/`failed`) plus
   `kb_chunks` rows. Only `ready` documents are searchable, so a half-ingested
   document is never returned (PLAN §6.1 step 8).

Week-2 deviations from PLAN, all deliberate:

* **No object storage.** Extracted text lives only in `kb_chunks`; the original
  bytes are dropped after parsing, so `reindex` re-embeds the stored chunks
  instead of re-parsing the source. A MinIO/S3 `storage_key` lands with the
  attachment work.
* **PDF page numbers are not preserved.** `kb_chunks` has no metadata column and
  no migration is added for Week 2, so a PDF chunk's `section_path` is the
  document title (headings, when the PDF contains ATX-style text, are still
  detected).
* **Single-page URL fetch only.** Sitemap crawling, `robots.txt` and per-host
  politeness are P1.

SSRF: `fetch_url` refuses non-`http(s)` schemes, credentials in the URL, hosts
that resolve to private/loopback/link-local/reserved addresses, and private
redirect targets. DNS rebinding between the check and the request is *not*
solved here (that needs a pinned-IP transport); it is Week 7 hardening.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import re
import socket
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import PurePath
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.domain.models import KbDocument
from app.domain.schemas import KbDocumentStatus, KbSourceType
from app.providers.factory import embedding_provider_for
from app.providers.resolver import resolve
from app.repositories import kb as kb_repo

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Backward-compatible provider shim (delegate to resolver, plan §8.3).
# --------------------------------------------------------------------------- #
async def get_embedding_provider(session: AsyncSession, org_id: UUID):
    resolved = await resolve(session, org_id, "embedding")
    return embedding_provider_for(resolved)


# --------------------------------------------------------------------------- #
# limits and constants
# --------------------------------------------------------------------------- #
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB, PLAN §6.1 ("size limit")
MAX_URL_BYTES = 5 * 1024 * 1024  # a documentation page is never 20 MB
FETCH_TIMEOUT_SECONDS = 10.0
MAX_REDIRECTS = 3
MIN_EXTRACTED_CHARS = 20

MAX_CHUNK_TOKENS = 700
CHUNK_OVERLAP_RATIO = 0.12
CHARS_PER_TOKEN = 4
EMBED_BATCH_SIZE = 32

# MIME allowlist. `source_type` is what gets stored in `kb_documents.source_type`.
_MIME_TYPES: dict[str, KbSourceType] = {
    "application/pdf": KbSourceType.pdf,
    "application/x-pdf": KbSourceType.pdf,
    "text/markdown": KbSourceType.markdown,
    "text/x-markdown": KbSourceType.markdown,
    "text/plain": KbSourceType.text,
    "text/html": KbSourceType.html,
    "application/xhtml+xml": KbSourceType.html,
}

_SUFFIX_TYPES: dict[str, KbSourceType] = {
    ".pdf": KbSourceType.pdf,
    ".md": KbSourceType.markdown,
    ".markdown": KbSourceType.markdown,
    ".mdown": KbSourceType.markdown,
    ".txt": KbSourceType.text,
    ".text": KbSourceType.text,
    ".html": KbSourceType.html,
    ".htm": KbSourceType.html,
    ".xhtml": KbSourceType.html,
}

ALLOWED_MIME_TYPES = frozenset(_MIME_TYPES)
ALLOWED_SUFFIXES = frozenset(_SUFFIX_TYPES)

# URL fetch accepts exactly the formats the parser understands.
_URL_MIME_TYPES = frozenset(
    {"application/pdf", "text/markdown", "text/x-markdown", "text/plain", "text/html",
     "application/xhtml+xml"}
)

_PRIVATE_HOST_SUFFIXES = (".local", ".internal", ".localhost", ".home.arpa", ".lan")
_PRIVATE_HOSTS = frozenset({"localhost", "localhost.localdomain", "ip6-localhost"})
_USER_AGENT = "TriageDesk/0.1 (+self-hosted KB ingestion; single page fetch)"

#: Maps a hostname to its IP addresses. Injectable for offline tests.
Resolver = Callable[[str], Iterable[str]]


# --------------------------------------------------------------------------- #
# errors
# --------------------------------------------------------------------------- #
class IngestionError(Exception):
    """Base class for a rejected or failed ingestion."""


class UnsupportedSourceError(IngestionError):
    """The MIME type / extension / file content is not something we can parse."""


class SourceTooLargeError(IngestionError):
    """Upload or fetched page exceeds the configured byte cap."""


class UnsafeUrlError(IngestionError):
    """The URL is not a public http(s) target (SSRF guard)."""


class FetchError(IngestionError):
    """The remote host answered badly, timed out, or redirected in a loop."""


class DocumentNotFoundError(IngestionError):
    """No such document in this organization."""


# --------------------------------------------------------------------------- #
# text cleaning
# --------------------------------------------------------------------------- #
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_TRAILING_WS_RE = re.compile(r"[ \t]+$")
_BLANK_RUN_RE = re.compile(r"\n{3,}")
_SPACE_RUN_RE = re.compile(r"(?<=\S)[ \t]{2,}")


def normalize_text(text: str) -> str:
    """Normalize line endings, invisible characters and whitespace.

    Runs of spaces are collapsed **outside** fenced code blocks only, so YAML
    samples and indented code survive ingestion intact.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "")

    out: list[str] = []
    in_fence = False
    for line in text.split("\n"):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            out.append(_TRAILING_WS_RE.sub("", line))
            continue
        if in_fence:
            out.append(_TRAILING_WS_RE.sub("", line))
        else:
            out.append(_TRAILING_WS_RE.sub("", _SPACE_RUN_RE.sub(" ", line)))

    return _BLANK_RUN_RE.sub("\n\n", "\n".join(out)).strip()


def content_hash(text: str) -> str:
    """SHA-256 of the *normalized* text — the idempotency key for re-ingest."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def estimate_tokens(text: str) -> int:
    """Cheap token estimate: ~4 characters per token (PLAN §6.1)."""
    return max(1, (len(text) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN)


# --------------------------------------------------------------------------- #
# HTML → text
# --------------------------------------------------------------------------- #
class _HtmlToText(HTMLParser):
    """Tiny HTML → markdown-ish text extractor.

    Structure is preserved where it matters for chunking and reading: `h1`–`h6`
    become `#` headings (so `section_path` works the same way as for markdown),
    `<pre>` becomes a fenced code block whose whitespace is kept verbatim, list
    items become `-` bullets, and nav/script/style/footer boilerplate is dropped.
    """

    _SKIP = frozenset(
        {"script", "style", "nav", "header", "footer", "aside", "form", "noscript",
         "svg", "iframe", "template", "button", "select"}
    )
    # Tags that bound a block of text; each one forces a line break.
    _BLOCK_TAGS = frozenset(
        {"p", "div", "section", "article", "table", "tr", "blockquote", "figure",
         "main", "dl", "dt", "dd", "br", "ul", "ol", "li"}
    )
    _HEADINGS = {f"h{level}": level for level in range(1, 7)}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0
        self._pre_depth = 0
        self._in_title = False
        self.title = ""

    # -- helpers ---------------------------------------------------------- #
    def _emit(self, text: str) -> None:
        if self._skip_depth == 0:
            self._parts.append(text)

    def _break(self, count: int = 1) -> None:
        if self._skip_depth == 0:
            self._parts.append("\n" * count)

    # -- parser hooks ----------------------------------------------------- #
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return

        if tag in self._HEADINGS:
            self._break(2)
            self._emit("#" * self._HEADINGS[tag] + " ")
        elif tag == "title":
            self._in_title = True
        elif tag == "pre":
            self._break(2)
            self._emit("```\n")
            self._pre_depth += 1
        elif tag == "code" and not self._pre_depth:
            self._emit("`")
        elif tag == "li":
            self._break()
            self._emit("- ")
        elif tag in self._BLOCK_TAGS:
            self._break()

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return

        if tag in self._HEADINGS:
            self._break(2)
        elif tag == "title":
            self._in_title = False
        elif tag == "pre":
            self._pre_depth = max(0, self._pre_depth - 1)
            self._emit("\n```\n")
        elif tag == "code" and not self._pre_depth:
            self._emit("`")
        elif tag in self._BLOCK_TAGS:
            self._break()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title = f"{self.title} {data}".strip()
            return
        if self._skip_depth:
            return
        if self._pre_depth:
            self._parts.append(data)
        else:
            self._parts.append(re.sub(r"\s+", " ", data))

    # -- result ----------------------------------------------------------- #
    def text(self) -> str:
        return normalize_text("".join(self._parts))


def parse_html(document: str) -> tuple[str, str]:
    """Return `(text, title)` for an HTML document."""
    parser = _HtmlToText()
    parser.feed(document)
    parser.close()
    return parser.text(), parser.title


# --------------------------------------------------------------------------- #
# source detection + extraction
# --------------------------------------------------------------------------- #
def detect_source_type(
    filename: str | None, content_type: str | None
) -> KbSourceType:
    """Resolve a source type from MIME type and/or file name; else raise.

    The MIME type wins when it is in the allowlist. `application/octet-stream`
    (what Windows often sends for `.md`) and an empty type fall back to the
    extension. Anything else is rejected — no sniffing, no "just decode it".
    """
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime in _MIME_TYPES:
        return _MIME_TYPES[mime]

    suffix = PurePath(filename or "").suffix.lower()
    if suffix in _SUFFIX_TYPES:
        return _SUFFIX_TYPES[suffix]

    if mime in {"application/octet-stream", "", "binary/octet-stream"}:
        raise UnsupportedSourceError(
            "Unsupported file type: send a PDF, Markdown, plain-text or HTML file "
            "with a .pdf/.md/.txt/.html extension"
        )
    raise UnsupportedSourceError(
        f"Unsupported MIME type {mime!r}; allowed: {', '.join(sorted(ALLOWED_MIME_TYPES))}"
    )


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _extract_pdf(data: bytes) -> str:
    import pymupdf  # imported lazily: keeps module import cheap

    if not data.lstrip()[:5].startswith(b"%PDF"):
        raise UnsupportedSourceError("File does not look like a PDF")

    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001 - pymupdf raises its own hierarchy
        raise UnsupportedSourceError("Could not open the PDF") from exc

    try:
        if document.needs_pass:
            raise UnsupportedSourceError("Password-protected PDFs are not supported")
        pages = [page.get_text("text") for page in document]
    finally:
        document.close()

    text = "\n\n".join(pages)
    # Re-join words split across lines ("refun-\nding" -> "refunding").
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    return normalize_text(text)


def extract_text(data: bytes, source_type: KbSourceType) -> tuple[str, str]:
    """Return `(text, title)` extracted from the raw bytes.

    The title is only meaningful for HTML (`<title>`); callers fall back to the
    filename or an explicit title otherwise.
    """
    if len(data) > MAX_UPLOAD_BYTES:
        raise SourceTooLargeError(
            f"Source is {len(data)} bytes; the limit is {MAX_UPLOAD_BYTES} bytes"
        )

    if source_type is KbSourceType.pdf:
        return _extract_pdf(data), ""

    raw = _decode(data)
    if source_type is KbSourceType.html:
        return parse_html(raw)

    return normalize_text(raw), ""


# --------------------------------------------------------------------------- #
# chunking
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class Chunk:
    index: int
    text: str
    section_path: str | None
    token_count: int


@dataclass(slots=True)
class _Atom:
    """Smallest indivisible unit of text inside a section."""

    text: str
    newline_before: bool = False


_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_WORD_SPLIT_RE = re.compile(r"\s+")


def _render(atoms: list[_Atom]) -> str:
    out = ""
    for atom in atoms:
        if out:
            out += "\n" if atom.newline_before else " "
        out += atom.text
    return out


def _hard_split(text: str, limit: int, *, newline_before: bool = False) -> list[_Atom]:
    """Split one oversized blob into word-boundary pieces of at most `limit` chars."""
    pieces: list[_Atom] = []
    remaining = text
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = window.rfind(" ")
        if cut <= limit // 2:  # no useful word boundary (minified JS, long URL)
            cut = limit
        pieces.append(_Atom(window[:cut].rstrip(), newline_before))
        remaining = remaining[cut:].lstrip()
        newline_before = False
    if remaining:
        pieces.append(_Atom(remaining, newline_before))
    return pieces


def _atoms_for_block(block: str, limit: int) -> list[_Atom]:
    """Split a paragraph / code block into atoms no larger than half a chunk."""
    atom_limit = max(1, limit // 2)

    if _FENCE_RE.match(block.split("\n", 1)[0]) or block.startswith("    "):
        # Fenced or indented code: keep lines intact, they are read verbatim.
        atoms: list[_Atom] = []
        for line in block.split("\n"):
            if len(line) <= atom_limit:
                atoms.append(_Atom(line, newline_before=True))
            else:
                atoms.extend(_hard_split(line, atom_limit, newline_before=True))
        return [atom for atom in atoms if atom.text]

    if block.startswith("- "):
        # Bullet list: one atom per item so the bullets stay on their own lines.
        atoms = []
        for line in block.split("\n"):
            stripped = line.strip()
            if not stripped:
                continue
            if len(stripped) <= atom_limit:
                atoms.append(_Atom(stripped, newline_before=True))
            else:
                atoms.extend(_hard_split(stripped, atom_limit, newline_before=True))
        return atoms

    sentences = [part.strip() for part in _SENTENCE_SPLIT_RE.split(block.replace("\n", " "))]
    atoms = []
    for sentence in sentences:
        if not sentence:
            continue
        if len(sentence) <= atom_limit:
            atoms.append(_Atom(sentence))
        else:
            atoms.extend(_hard_split(sentence, atom_limit))
    return atoms


def _pack(atoms: list[_Atom], limit: int, overlap_chars: int) -> list[str]:
    """Greedily pack atoms into windows of <= `limit` chars with tail overlap."""
    windows: list[str] = []
    window: list[_Atom] = []

    for atom in atoms:
        if window and len(_render([*window, atom])) > limit:
            closed = _render(window).strip()
            windows.append(closed)
            window = []

            if overlap_chars > 0:
                # Carry the tail of the window we just closed into the next one,
                # so a sentence split across a boundary is visible to both.
                tail = closed[-overlap_chars:].strip()
                if " " in tail:
                    tail = tail.split(" ", 1)[1].strip()  # start on a word boundary
                if tail and len(_render([_Atom(tail), atom])) <= limit:
                    window = [_Atom(tail)]

        window.append(atom)

    if window:
        windows.append(_render(window).strip())

    return [text for text in windows if text]


def _sections(text: str) -> list[tuple[str | None, str]]:
    """Split markdown-ish text into `(section_path, body)` pairs by ATX headings."""
    stack: list[tuple[int, str]] = []
    body: list[str] = []
    sections: list[tuple[str | None, str]] = []

    def flush() -> None:
        path = " > ".join(title for _, title in stack) or None
        sections.append((path, "\n".join(body).strip()))

    for line in text.split("\n"):
        match = _HEADING_RE.match(line)
        if match is None:
            body.append(line)
            continue
        flush()
        body = []
        level = len(match.group(1))
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, match.group(2).strip()))

    flush()
    return [(path, body_text) for path, body_text in sections if body_text]


def _blocks(body: str) -> list[str]:
    """Split a section body into paragraph / code blocks on blank lines."""
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False

    for line in body.split("\n"):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            current.append(line)
            continue
        if in_fence:
            current.append(line)
            continue
        if not line.strip():
            if current:
                blocks.append("\n".join(current).strip())
                current = []
            continue
        current.append(line)

    if current:
        blocks.append("\n".join(current).strip())
    return [block for block in blocks if block]


def chunk_text(
    text: str,
    *,
    max_tokens: int = MAX_CHUNK_TOKENS,
    overlap_ratio: float = CHUNK_OVERLAP_RATIO,
    default_section: str | None = None,
) -> list[Chunk]:
    """Heading-aware chunker: ~`max_tokens` per chunk, `overlap_ratio` overlap.

    Deterministic: the same input always produces the same chunk indices and
    texts, which is what makes `content_hash` a usable idempotency key.
    """
    if not 0.0 <= overlap_ratio < 0.5:
        raise ValueError("overlap_ratio must be in [0, 0.5)")

    limit = max(1, max_tokens * CHARS_PER_TOKEN)
    overlap_chars = int(limit * overlap_ratio)

    chunks: list[Chunk] = []
    for section_path, body in _sections(normalize_text(text)):
        atoms: list[_Atom] = []
        for block in _blocks(body):
            atoms.extend(_atoms_for_block(block, limit))

        for window in _pack(atoms, limit, overlap_chars):
            chunks.append(
                Chunk(
                    index=len(chunks),
                    text=window,
                    section_path=section_path or default_section,
                    token_count=estimate_tokens(window),
                )
            )

    return chunks


# --------------------------------------------------------------------------- #
# SSRF guard + URL fetch
# --------------------------------------------------------------------------- #
def _resolve_host(host: str) -> list[str]:
    """All A/AAAA addresses for `host`. Blocking by design (called in a thread)."""
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return sorted({str(info[4][0]) for info in infos})


def _is_public_address(raw: str) -> bool:
    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def validate_public_url(url: str, *, resolver: Resolver | None = None) -> None:
    """Raise `UnsafeUrlError` unless `url` is a public http/https target.

    `resolver` is injectable so the guard is unit-testable offline; it must map a
    hostname to a list of IP strings.
    """
    candidate = (url or "").strip()
    if not candidate:
        raise UnsafeUrlError("URL is empty")

    parts = urlsplit(candidate)
    if parts.scheme not in {"http", "https"}:
        raise UnsafeUrlError("Only http:// and https:// URLs can be fetched")
    if parts.username or parts.password:
        raise UnsafeUrlError("Credentials in the URL are not allowed")

    host = (parts.hostname or "").strip().rstrip(".")
    if not host:
        raise UnsafeUrlError("URL has no host")

    lowered = host.lower()
    if lowered in _PRIVATE_HOSTS or lowered.endswith(_PRIVATE_HOST_SUFFIXES):
        raise UnsafeUrlError(f"Refusing to fetch a private host: {host}")

    try:
        ipaddress.ip_address(host)
    except ValueError:
        addresses: list[str] = []
    else:
        addresses = [host]

    if not addresses:
        resolve: Resolver = resolver if resolver is not None else _resolve_host
        try:
            addresses = list(resolve(host))
        except OSError as exc:
            raise UnsafeUrlError(f"Could not resolve host {host!r}") from exc
        if not addresses:
            raise UnsafeUrlError(f"Could not resolve host {host!r}")

    for address in addresses:
        if not _is_public_address(address):
            raise UnsafeUrlError(
                f"Refusing to fetch {host}: it resolves to the non-public address {address}"
            )


async def fetch_url(
    url: str,
    *,
    timeout: float = FETCH_TIMEOUT_SECONDS,
    max_bytes: int = MAX_URL_BYTES,
) -> tuple[bytes, str]:
    """Fetch a single public page. Returns `(body, content_type)`.

    Redirects are followed manually so every hop is re-validated by the SSRF
    guard (an open redirect to `http://169.254.169.254/` is the classic bypass).
    """
    await asyncio.to_thread(validate_public_url, url)

    current = url.strip()
    headers = {"User-Agent": _USER_AGENT, "Accept": "text/html,text/plain,application/pdf"}

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout), follow_redirects=False
        ) as client:
            for _ in range(MAX_REDIRECTS + 1):
                async with client.stream("GET", current, headers=headers) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise FetchError("Redirect without a Location header")
                        current = str(httpx.URL(current).join(location))
                        await asyncio.to_thread(validate_public_url, current)
                        continue

                    if response.status_code >= 400:
                        raise FetchError(
                            f"{current} returned HTTP {response.status_code}"
                        )

                    content_type = (
                        response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    )
                    if content_type not in _URL_MIME_TYPES:
                        raise UnsupportedSourceError(
                            f"URL returned unsupported content type {content_type or 'unknown'!r}"
                        )

                    body = bytearray()
                    async for block in response.aiter_bytes():
                        body.extend(block)
                        if len(body) > max_bytes:
                            raise SourceTooLargeError(
                                f"URL body exceeded {max_bytes} bytes"
                            )
                    return bytes(body), content_type
    except httpx.TimeoutException as exc:
        raise FetchError(f"Timed out after {timeout:g}s fetching {url}") from exc
    except httpx.HTTPError as exc:
        raise FetchError(f"Could not fetch {url}: {exc}") from exc

    raise FetchError(f"Too many redirects (>{MAX_REDIRECTS}) fetching {url}")


# --------------------------------------------------------------------------- #
# persistence
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class IngestedDocument:
    document: KbDocument
    chunk_count: int
    embedding_model: str
    reused: bool = False


async def _embed(
    session: AsyncSession,
    org_id: UUID,
    texts: list[str],
) -> tuple[list[list[float]], str]:
    """Embed in batches with `input_type="passage"` and validate the dimensions."""
    provider = await get_embedding_provider(session, org_id)
    dimensions = get_settings().embedding_dimensions
    vectors: list[list[float]] = []
    model = "unknown"

    for start in range(0, len(texts), EMBED_BATCH_SIZE):
        batch = texts[start : start + EMBED_BATCH_SIZE]
        result = await provider.embed(batch, input_type="passage")
        model = result.model
        if len(result.vectors) != len(batch):
            raise IngestionError(
                f"Embedding provider returned {len(result.vectors)} vectors for {len(batch)} texts"
            )
        for vector in result.vectors:
            if len(vector) != dimensions:
                raise IngestionError(
                    f"Embedding dimension mismatch: provider returned {len(vector)}, "
                    f"the column is vector({dimensions})"
                )
        vectors.extend(result.vectors)

    return vectors, model


async def ingest_text(
    session: AsyncSession,
    *,
    org_id: UUID,
    title: str,
    content: str,
    source_type: KbSourceType = KbSourceType.text,
    source_url: str | None = None,
    product: str | None = None,
    version: str | None = None,
    locale: str = "en",
    department_id: UUID | None = None,
    classification: str = "internal",
) -> IngestedDocument:
    """Chunk, embed and persist one document. Idempotent on `(org, content_hash)`."""
    normalized = normalize_text(content)
    if len(normalized) < MIN_EXTRACTED_CHARS:
        raise IngestionError(
            "No extractable text found (the source is empty, scanned, or boilerplate only)"
        )

    digest = content_hash(normalized)
    document = await kb_repo.find_by_content_hash(
        session, org_id=org_id, content_hash=digest
    )
    reused = document is not None and document.status == KbDocumentStatus.ready.value

    chunks = chunk_text(normalized, default_section=title)
    if not chunks:
        raise IngestionError("Chunking produced no chunks")

    if document is None:
        document = await kb_repo.create_document(
            session,
            org_id=org_id,
            title=title,
            source_type=source_type.value,
            source_url=source_url,
            product=product,
            version=version,
            locale=locale,
            status=KbDocumentStatus.pending.value,
            content_hash=digest,
            department_id=department_id,
            classification=classification,
        )
    elif reused:
        chunk_count = await kb_repo.count_chunks(session, org_id=org_id, document_id=document.id)
        logger.info(
            "kb re-ingest reused document %s (hash %s) for org %s",
            document.id,
            digest[:12],
            org_id,
        )
        return IngestedDocument(
            document=document,
            chunk_count=chunk_count,
            embedding_model="unchanged",
            reused=True,
        )
    else:
        # A previous attempt failed after the row was created: reuse the id.
        await kb_repo.delete_chunks(session, org_id=org_id, document_id=document.id)
        document.title = title
        document.source_type = source_type.value
        document.source_url = source_url
        document.product = product
        document.version = version
        document.locale = locale
        document.department_id = department_id
        document.classification = classification

    document.status = KbDocumentStatus.pending.value
    await session.flush()

    try:
        vectors, model = await _embed(session, org_id, [chunk.text for chunk in chunks])
        await kb_repo.create_chunks(
            session,
            org_id=org_id,
            document_id=document.id,
            rows=[
                (
                    chunk.index,
                    chunk.text,
                    chunk.section_path,
                    chunk.token_count,
                    vector,
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            ],
        )
    except Exception:
        document.status = KbDocumentStatus.failed.value
        raise

    document.status = KbDocumentStatus.ready.value
    document.updated_at = kb_repo.utcnow()
    await session.flush()

    return IngestedDocument(
        document=document, chunk_count=len(chunks), embedding_model=model, reused=False
    )


async def ingest_file(
    session: AsyncSession,
    *,
    org_id: UUID,
    filename: str,
    content_type: str | None,
    data: bytes,
    title: str | None = None,
    product: str | None = None,
    version: str | None = None,
    locale: str = "en",
    department_id: UUID | None = None,
    classification: str = "internal",
) -> IngestedDocument:
    """Ingest an uploaded file (PDF/MD/TXT/HTML)."""
    if not data:
        raise IngestionError("Uploaded file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise SourceTooLargeError(
            f"Uploaded file is {len(data)} bytes; the limit is {MAX_UPLOAD_BYTES} bytes"
        )

    source_type = detect_source_type(filename, content_type)
    text, html_title = extract_text(data, source_type)

    resolved_title = (
        title
        or html_title
        or PurePath(filename).stem.replace("_", " ").replace("-", " ").strip()
        or "Untitled document"
    )
    return await ingest_text(
        session,
        org_id=org_id,
        title=resolved_title[:300],
        content=text,
        source_type=source_type,
        product=product,
        version=version,
        locale=locale,
        department_id=department_id,
        classification=classification,
    )


async def ingest_url(
    session: AsyncSession,
    *,
    org_id: UUID,
    url: str,
    title: str | None = None,
    product: str | None = None,
    version: str | None = None,
    locale: str = "en",
    department_id: UUID | None = None,
    classification: str = "internal",
) -> IngestedDocument:
    """Fetch one page and ingest it. Single page only — no crawling."""
    data, content_type = await fetch_url(url)
    source_type = detect_source_type(url.rsplit("/", 1)[-1], content_type)
    text, html_title = extract_text(data, source_type)

    resolved_title = title or html_title or urlsplit(url).path.rsplit("/", 1)[-1]
    return await ingest_text(
        session,
        org_id=org_id,
        title=(resolved_title or url)[:300],
        content=text,
        source_type=source_type,
        source_url=url,
        product=product,
        version=version,
        locale=locale,
        department_id=department_id,
        classification=classification,
    )


@dataclass(slots=True)
class ReindexResult:
    document: KbDocument
    chunk_count: int
    embedding_model: str


async def reindex_document(
    session: AsyncSession, *, org_id: UUID, document_id: UUID
) -> ReindexResult:
    """Re-embed a document's stored chunks in place.

    No re-parsing: the original bytes are not stored in Week 2 (see the module
    docstring), so `reindex` re-embeds the text already in `kb_chunks`. Chunk
    boundaries and `section_path` values are preserved, so a fake → live
    embedding-provider switch is the intended use.
    """
    document = await kb_repo.get_document(session, org_id=org_id, document_id=document_id)
    if document is None:
        raise DocumentNotFoundError("Document not found")

    chunks = await kb_repo.list_chunks(session, org_id=org_id, document_id=document_id)
    if not chunks:
        raise IngestionError("Document has no chunks to re-embed")

    vectors, model = await _embed(session, org_id, [chunk.content for chunk in chunks])
    for chunk, vector in zip(chunks, vectors, strict=True):
        chunk.embedding = vector
        chunk.token_count = estimate_tokens(chunk.content)

    # Record which space the vectors are in now; the embedding-impact panel counts documents
    # whose model differs from the active binding, so leaving this stale would keep
    # reporting a finished reindex as pending.
    document.embedding_model = model
    document.embedding_dimensions = get_settings().embedding_dimensions
    document.status = KbDocumentStatus.ready.value
    document.updated_at = kb_repo.utcnow()
    await session.flush()

    return ReindexResult(document=document, chunk_count=len(chunks), embedding_model=model)


SourceKind = Literal["file", "url", "text"]
