"""HTTP + Postgres integration tests for Week-2 KB ingestion and retrieval.

Gated: set `RUN_DB_TESTS=1`. Same transaction-rollback fixture as
`tests/test_api_db.py` — nothing survives a run.

    $env:RUN_DB_TESTS = "1"
    .\\.venv\\Scripts\\python.exe -m pytest tests/test_kb_db.py -q

No network: the embedding provider is the `fake` adapter and the URL test
monkeypatches `ingestion.fetch_url`.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass

import pymupdf
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.core.config import get_settings
from app.core.db import build_engine, normalize_url, reset_scope
from app.domain.models import KbChunk
from app.main import app
from app.services import ingestion

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_DB_TESTS") != "1",
    reason="Postgres integration tests are opt-in: set RUN_DB_TESTS=1",
)

PASSWORD = "correct-horse-battery-staple"
ClientFactory = Callable[[], Awaitable[AsyncClient]]

REFUND_DOC = """# Refunds

Our refund window is 30 days from delivery. Refunds are processed within
5 business days.

## Partial refunds

A partial refund is issued when a single item in an order is defective.

# Shipping

Orders ship within two business days.
"""


@dataclass(slots=True)
class KbEnv:
    """The rolled-back session plus a client factory bound to it."""

    make: ClientFactory
    session: AsyncSession


@pytest.fixture
async def kb_env() -> AsyncIterator[KbEnv]:
    settings = get_settings()
    raw_url = settings.test_database_url or settings.database_url
    engine = build_engine(normalize_url(raw_url))
    connection = await engine.connect()
    transaction = await connection.begin()
    session = AsyncSession(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async def _override() -> AsyncIterator[AsyncSession]:
        await reset_scope(session)  # requests share one outer txn; drop prior role switch
        yield session

    app.dependency_overrides[get_db] = _override
    transport = ASGITransport(app=app)

    async with AsyncExitStack() as stack:

        async def make() -> AsyncClient:
            return await stack.enter_async_context(
                AsyncClient(transport=transport, base_url="http://test")
            )

        try:
            yield KbEnv(make=make, session=session)
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()
            await connection.close()
            await engine.dispose()


@pytest.fixture
async def api(kb_env: KbEnv) -> ClientFactory:
    return kb_env.make


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
async def register(api: ClientFactory, *, org_name: str, email: str) -> AsyncClient:
    client = await api()
    response = await client.post(
        "/api/v1/auth/register",
        json={"org_name": org_name, "email": email, "password": PASSWORD, "name": "Owner"},
    )
    assert response.status_code == 201, response.text
    return client


async def login(api: ClientFactory, *, email: str) -> AsyncClient:
    client = await api()
    response = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return client


async def add_user(
    owner: AsyncClient, *, email: str, role: str
) -> dict[str, object]:
    response = await owner.post(
        "/api/v1/admin/users",
        json={"email": email, "password": PASSWORD, "name": "Teammate", "role": role},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def ingest(
    client: AsyncClient,
    *,
    title: str = "Support Handbook",
    content: str = REFUND_DOC,
    product: str | None = "triagedesk",
    version: str | None = "1.0",
    locale: str = "en",
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/kb/documents",
        json={
            "title": title,
            "content": content,
            "product": product,
            "version": version,
            "locale": locale,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


async def search(
    client: AsyncClient, query: str, **filters: object
) -> list[dict[str, object]]:
    response = await client.post(
        "/api/v1/kb/search", json={"query": query, "top_k": 5, **filters}
    )
    assert response.status_code == 200, response.text
    return response.json()


def make_pdf(text: str) -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    payload = document.tobytes()
    document.close()
    return payload


# --------------------------------------------------------------------------- #
# ingestion + retrieval
# --------------------------------------------------------------------------- #
async def test_paste_ingest_persists_chunks_and_search_finds_them(
    api: ClientFactory,
) -> None:
    owner = await register(api, org_name="KB Paste Co", email="owner@kbpaste.test")
    await add_user(owner, email="agent@kbpaste.test", role="agent")
    agent = await login(api, email="agent@kbpaste.test")

    created = await ingest(agent)
    assert created["status"] == "ready"
    assert created["source_type"] == "text"
    assert created["chunk_count"] >= 2
    assert created["dimensions"] == 1536
    assert created["reused"] is False
    assert created["embedding_model"] == "fake-embedding"

    listed = (await agent.get("/api/v1/kb/documents")).json()
    assert len(listed) == 1
    document = listed[0]
    assert document["id"] == created["document_id"]
    assert document["status"] == "ready"
    assert document["chunk_count"] == created["chunk_count"]
    assert document["product"] == "triagedesk"
    assert document["content_hash"]

    hits = await search(agent, "how long is the refund window?")
    assert hits, "hybrid search returned nothing"
    assert any(hit["document_id"] == created["document_id"] for hit in hits)
    top = hits[0]
    assert {"chunk_id", "score", "text", "document_title", "section_path"} <= set(top)
    assert top["document_title"] == "Support Handbook"
    assert "[1]" not in top["text"]
    # A cited chunk must carry the path that proves where it came from.
    assert any(hit["section_path"].startswith("Refunds") for hit in hits if hit["section_path"])


async def test_reingest_is_idempotent_by_content_hash(api: ClientFactory) -> None:
    owner = await register(api, org_name="KB Idempotent Co", email="owner@kbidem.test")

    first = await ingest(owner)
    second = await ingest(owner, content=REFUND_DOC.replace("  ", " "))  # same text

    assert second["reused"] is True
    assert second["document_id"] == first["document_id"]
    assert second["chunk_count"] == first["chunk_count"]

    listed = (await owner.get("/api/v1/kb/documents")).json()
    assert len(listed) == 1


async def test_search_filters_by_product_version_and_locale(api: ClientFactory) -> None:
    owner = await register(api, org_name="KB Filters Co", email="owner@kbfilter.test")

    await ingest(owner, title="Desk Docs", content=REFUND_DOC, product="triagedesk", version="1.0")
    await ingest(
        owner,
        title="Desk Docs 2",
        content=REFUND_DOC + "\n\nDesk version two adds a 60 day window.\n",
        product="triagedesk",
        version="2.0",
    )
    await ingest(
        owner,
        title="Docs DE",
        content=REFUND_DOC + "\n\nRückerstattung innerhalb von 30 Tagen.\n",
        product="triagedesk",
        version="1.0",
        locale="de",
    )
    await ingest(
        owner,
        title="Other Product",
        content=REFUND_DOC + "\n\nOther product refund window notes.\n",
        product="other",
        version="9.9",
    )

    everything = await search(owner, "refund window")
    assert len({hit["document_title"] for hit in everything}) > 1

    product_only = await search(owner, "refund window", product="other")
    assert {hit["document_title"] for hit in product_only} == {"Other Product"}

    version_only = await search(owner, "refund window", version="2.0")
    assert {hit["document_title"] for hit in version_only} == {"Desk Docs 2"}

    locale_only = await search(owner, "refund window", locale="de")
    assert {hit["document_title"] for hit in locale_only} == {"Docs DE"}

    no_match = await search(owner, "refund window", product="does-not-exist")
    assert no_match == []


async def test_kb_is_org_isolated(api: ClientFactory) -> None:
    owner_a = await register(api, org_name="KB Alpha", email="owner@kb-alpha.test")
    owner_b = await register(api, org_name="KB Beta", email="owner@kb-beta.test")

    created = await ingest(owner_a, content=REFUND_DOC + "\n\nAlpha-only watermark token.\n")
    document_id = created["document_id"]

    # Beta sees nothing, anywhere.
    assert (await owner_b.get("/api/v1/kb/documents")).json() == []
    assert await search(owner_b, "Alpha-only watermark") == []

    # Beta cannot reindex Alpha's document: 404, never 403.
    assert (
        await owner_b.post(f"/api/v1/kb/documents/{document_id}/reindex")
    ).status_code == 404

    # Alpha still can.
    assert (await owner_a.post(f"/api/v1/kb/documents/{document_id}/reindex")).status_code == 200


async def test_reindex_reembeds_without_changing_chunks(api: ClientFactory) -> None:
    owner = await register(api, org_name="KB Reindex Co", email="owner@kbreindex.test")

    created = await ingest(owner)
    document_id = created["document_id"]

    response = await owner.post(f"/api/v1/kb/documents/{document_id}/reindex")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["chunk_count"] == created["chunk_count"]
    assert body["embedding_model"] == "fake-embedding"

    listed = (await owner.get("/api/v1/kb/documents")).json()
    assert listed[0]["status"] == "ready"
    assert listed[0]["chunk_count"] == created["chunk_count"]

    # Chunks are still searchable after the re-embed.
    assert await search(owner, "refund window")


# --------------------------------------------------------------------------- #
# upload + URL sources
# --------------------------------------------------------------------------- #
async def test_markdown_upload_is_parsed_and_searchable(api: ClientFactory) -> None:
    owner = await register(api, org_name="KB Upload Co", email="owner@kbupload.test")

    response = await owner.post(
        "/api/v1/kb/documents/upload",
        files={"file": ("refunds.md", REFUND_DOC.encode(), "text/markdown")},
        data={"product": "triagedesk", "locale": "en"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source_type"] == "markdown"
    assert body["status"] == "ready"
    assert body["chunk_count"] >= 2

    # No explicit title: derived from the filename.
    listed = (await owner.get("/api/v1/kb/documents")).json()
    assert listed[0]["title"] == "refunds"

    hits = await search(owner, "partial refund defective item")
    assert any(hit["document_id"] == body["document_id"] for hit in hits)


async def test_pdf_upload_extracts_text(api: ClientFactory) -> None:
    owner = await register(api, org_name="KB Pdf Co", email="owner@kbpdf.test")

    payload = make_pdf("Refund window is 30 days for EU customers.")
    response = await owner.post(
        "/api/v1/kb/documents/upload",
        files={"file": ("policy.pdf", payload, "application/pdf")},
        data={"title": "PDF Refund Policy"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source_type"] == "pdf"
    assert body["chunk_count"] >= 1

    hits = await search(owner, "EU refund window 30 days")
    assert any(hit["document_id"] == body["document_id"] for hit in hits)


async def test_upload_rejects_unsupported_types_and_oversize(
    api: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await register(api, org_name="KB Reject Co", email="owner@kbreject.test")

    unsupported = await owner.post(
        "/api/v1/kb/documents/upload",
        files={"file": ("setup.exe", b"MZ\x90\x00", "application/x-msdownload")},
    )
    assert unsupported.status_code == 415, unsupported.text

    monkeypatch.setattr(ingestion, "MAX_UPLOAD_BYTES", 16)
    too_big = await owner.post(
        "/api/v1/kb/documents/upload",
        files={"file": ("notes.txt", b"x" * 64, "text/plain")},
    )
    assert too_big.status_code == 413, too_big.text


async def test_url_source_ingests_html_without_network(
    api: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await register(api, org_name="KB Url Co", email="owner@kburl.test")

    html = (
        "<html><head><title>Refund Policy</title></head><body>"
        "<nav>Home</nav><h1>Refund Policy</h1>"
        "<p>Refunds are processed within 5 business days.</p>"
        "<h2>EU</h2><p>EU customers get 14 days by law.</p>"
        "</body></html>"
    )

    async def fake_fetch(url: str, **_: object) -> tuple[bytes, str]:
        assert url == "https://docs.example.com/refunds"
        return html.encode(), "text/html"

    monkeypatch.setattr(ingestion, "fetch_url", fake_fetch)

    response = await owner.post(
        "/api/v1/kb/sources",
        json={"url": "https://docs.example.com/refunds", "product": "triagedesk"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source_type"] == "html"

    listed = (await owner.get("/api/v1/kb/documents")).json()
    assert listed[0]["title"] == "Refund Policy"  # from <title>
    assert listed[0]["source_url"] == "https://docs.example.com/refunds"

    hits = await search(owner, "EU refund days")
    assert any(hit["document_id"] == body["document_id"] for hit in hits)


async def test_url_source_rejects_a_private_host(api: ClientFactory) -> None:
    owner = await register(api, org_name="KB SSRF Co", email="owner@kbssrf.test")

    response = await owner.post(
        "/api/v1/kb/sources", json={"url": "http://169.254.169.254/latest/meta-data/"}
    )
    assert response.status_code == 400, response.text
    assert "non-public" in response.json()["detail"]

    # Nothing was persisted for a rejected source.
    assert (await owner.get("/api/v1/kb/documents")).json() == []


# --------------------------------------------------------------------------- #
# RBAC
# --------------------------------------------------------------------------- #
async def test_requesters_have_no_kb_access(api: ClientFactory) -> None:
    owner = await register(api, org_name="KB RBAC Co", email="owner@kbrbac.test")
    await add_user(owner, email="agent@kbrbac.test", role="agent")
    await add_user(owner, email="user@kbrbac.test", role="requester")
    agent = await login(api, email="agent@kbrbac.test")
    requester = await login(api, email="user@kbrbac.test")

    document_id = (await ingest(agent))["document_id"]

    assert (await requester.get("/api/v1/kb/documents")).status_code == 403
    assert (
        await requester.post(
            "/api/v1/kb/documents", json={"title": "x", "content": "y" * 100}
        )
    ).status_code == 403
    assert (
        await requester.post(
            "/api/v1/kb/documents/upload",
            files={"file": ("notes.txt", b"hello world", "text/plain")},
        )
    ).status_code == 403
    assert (await requester.post("/api/v1/kb/search", json={"query": "refund"})).status_code == 403
    assert (
        await requester.post(f"/api/v1/kb/documents/{document_id}/reindex")
    ).status_code == 403


async def test_kb_endpoints_require_a_session(api: ClientFactory) -> None:
    anon = await api()

    for method, path in (
        ("GET", "/api/v1/kb/documents"),
        ("POST", "/api/v1/kb/documents/upload"),
        ("POST", "/api/v1/kb/sources"),
        ("POST", "/api/v1/kb/search"),
    ):
        response = await anon.request(
            method,
            path,
            json={"query": "refund"} if path.endswith("search") else None,
        )
        assert response.status_code == 401, f"{method} {path} -> {response.status_code}"


# --------------------------------------------------------------------------- #
# persisted rows (direct SQL, not the API)
# --------------------------------------------------------------------------- #
async def test_chunk_rows_carry_embeddings_tsv_and_section_paths(kb_env: KbEnv) -> None:
    owner = await register(kb_env.make, org_name="KB Rows Co", email="owner@kbrows.test")
    created = await ingest(owner)

    me = (await owner.get("/api/v1/me")).json()
    org_id = me["org"]["id"]

    statement = (
        select(KbChunk)
        .where(KbChunk.org_id == org_id, KbChunk.document_id == created["document_id"])
        .order_by(KbChunk.chunk_index)
    )
    chunks = list(await kb_env.session.scalars(statement))

    assert len(chunks) == created["chunk_count"]
    assert [chunk.chunk_index for chunk in chunks] == list(range(len(chunks)))
    for chunk in chunks:
        assert chunk.embedding is not None and len(chunk.embedding) == 1536
        assert chunk.token_count and chunk.token_count > 0
        assert chunk.section_path  # heading-aware, never lost
        # `tsv` is a generated column: Postgres filled it, we never inserted it.
        assert chunk.tsv


async def test_document_status_filter(api: ClientFactory) -> None:
    owner = await register(api, org_name="KB Status Co", email="owner@kbstatus.test")

    created = await ingest(owner)

    ready = (await owner.get("/api/v1/kb/documents", params={"status": "ready"})).json()
    assert [document["id"] for document in ready] == [created["document_id"]]
    assert (await owner.get("/api/v1/kb/documents", params={"status": "failed"})).json() == []
