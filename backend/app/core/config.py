"""Application settings, loaded from the repo-root `.env` (or backend/.env)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILES = (
    REPO_ROOT / ".env",
    REPO_ROOT / "backend" / ".env",
)

Provider = Literal["fake", "live"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILES,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---------- app ----------
    app_env: str = "development"
    app_name: str = "TriageDesk"
    app_base_url: str = "http://localhost:8000"
    web_origin: str = "http://localhost:3000"
    secret_key: str = "dev-only-change-me"
    # Comma-separated urlsafe-base64 32-byte Fernet keys. The first key encrypts;
    # every key decrypts (rotation). Never derived from `secret_key` (plan §8.2).
    credentials_encryption_key: str = ""

    # ---------- infra ----------
    database_url: str = "postgresql+asyncpg://triagedesk:triagedesk@localhost:5432/triagedesk"
    # Alembic / DDL only. Falls back to `database_url` with the `-pooler` suffix
    # stripped from the host (Neon's direct endpoint).
    database_url_direct: str = ""
    # Optional override for `RUN_DB_TESTS=1` integration tests; defaults to DATABASE_URL.
    test_database_url: str = ""
    # A pool checkout against a remote Postgres costs a full round trip (~350 ms
    # to Neon us-east-2 from India). `pool_pre_ping` adds another one to every
    # request; leave it off and let `pool_recycle` refresh long-lived connections.
    # Set DB_POOL_PRE_PING=true if the network drops sockets often.
    db_pool_pre_ping: bool = False
    # Seconds before a pooled connection is replaced on checkout. Must stay below
    # Neon's idle suspend (~300 s) so connections are recycled while still healthy.
    db_pool_recycle_seconds: int = 240
    redis_url: str = "redis://localhost:6379/0"
    s3_endpoint: str = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin"
    s3_bucket: str = "triagedesk"

    # ---------- auth ----------
    session_cookie_name: str = "td_session"
    access_token_ttl_minutes: int = 60
    # `None` derives from `app_env`: secure cookies everywhere except development.
    cookie_secure: bool | None = None

    # ---------- provider switches ----------
    decision_provider: Provider = "fake"
    embedding_provider: Provider = "fake"
    generation_provider: Provider = "fake"

    # ---------- gemini ----------
    gemini_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_decision_model: str = "gemini-decision-2"
    gemini_embed_model: str = "gemini-embedding-2"

    # ---------- anthropic ----------
    anthropic_api_key: str = ""
    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_model: str = "claude-haiku-5-5"
    anthropic_max_output_tokens: int = 1024

    # ---------- nvidia nim ----------
    nvidia_api_key: str = ""
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    nvidia_embed_model: str = "nvidia/nemotron-3.5-embed-8b"

    # ---------- mistral ----------
    mistral_api_key: str = ""
    mistral_base_url: str = "https://api.mistral.ai/v1"
    mistral_embed_model: str = "mistral-embed"
    # Which vendor serves EMBEDDING_PROVIDER=live. Switching it changes the vector space:
    # existing documents must be reindexed (POST /kb/documents/reindex-all).
    embedding_vendor: Literal["nvidia", "mistral"] = "nvidia"

    # ---------- retrieval / thresholds ----------
    embedding_dimensions: int = 1536
    retrieval_top_k: int = 20
    retrieval_rerank_top_n: int = 6
    duplicate_cosine_threshold: float = 0.86
    auto_route_confidence: float = 0.70
    review_route_confidence: float = 0.50
    auto_route_margin: float = 0.15
    min_in_scope: float = 0.80
    groundedness_threshold: float = 0.85

    # ---------- escalation ----------
    escalation_sla_hours: int = 8

    # ---------- PII redaction (PLAN.md §12) ----------
    # Redact PII before every model call and in logs. On by default; flip to
    # false only for local troubleshooting with synthetic data.
    pii_redaction_enabled: bool = True

    # ---------- Prompt-injection sanitisation (PLAN.md §12) ----------
    # Strip instruction-override spans from ticket text before every routing
    # model call and force human review of suspected tickets. On by default;
    # flip to false only for local troubleshooting with synthetic data.
    injection_detection_enabled: bool = True

    # ---------- Background queue (Arq worker on REDIS_URL) ----------
    # New tickets are triaged by `python -m arq app.worker.WorkerSettings`. The API only
    # enqueues while a worker heartbeat is visible; otherwise (or when false) it runs the
    # work in its own process, as before, so a missing worker never stalls triage.
    triage_queue_enabled: bool = True
    # Concurrent jobs per worker: the cap on simultaneous Decision/embedding/generation calls.
    worker_max_jobs: int = 5
    worker_job_timeout_seconds: int = 180

    # ---------- Rate limiting (fixed window, counters in Redis) ----------
    # Off in tests (conftest). When Redis is unreachable the limiter fails open and logs.
    rate_limit_enabled: bool = True
    # How many reverse proxies sit in front of the API. 0 trusts only the socket peer;
    # N takes the Nth address from the right of X-Forwarded-For (the one our edge saw).
    trusted_proxy_hops: int = 0
    rate_limit_login_per_ip_per_minute: int = 20
    rate_limit_login_per_email_per_15_minutes: int = 10
    rate_limit_register_per_ip_per_hour: int = 10
    rate_limit_ticket_create_per_user_per_minute: int = 20
    # Routing, drafts, related tickets, knowledge search: each spends model money.
    rate_limit_model_calls_per_user_per_minute: int = 30
    # Knowledge ingestion and reindexing embed whole documents.
    rate_limit_kb_write_per_user_per_minute: int = 10

    # ---------- Request body size (bytes) ----------
    max_request_body_bytes: int = 1 * 1024 * 1024
    # /kb/* takes uploads (20 MB, see ingestion.MAX_UPLOAD_BYTES) and pasted text.
    max_kb_request_body_bytes: int = 25 * 1024 * 1024

    # ---------- multi-agent pipeline ----------
    multi_agent_enabled: bool = False
    multi_agent_max_refinements: int = 2
    multi_agent_critic_threshold: float = 0.85
    multi_agent_relevance_threshold: float = 0.80

    @property
    def is_dev(self) -> bool:
        return self.app_env == "development"

    @property
    def secure_cookies(self) -> bool:
        """Explicit `COOKIE_SECURE` wins; otherwise secure outside development."""
        if self.cookie_secure is not None:
            return self.cookie_secure
        return not self.is_dev


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
