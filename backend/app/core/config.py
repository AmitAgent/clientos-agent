"""Application settings, read from environment variables and backend/.env."""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]

_DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-before-deploying"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = False
    cors_origins: str = "http://localhost:3000"
    git_sha: str = "unknown"

    # Authentication (1G)
    jwt_secret: str = _DEV_JWT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 480

    # Background jobs (1J)
    job_max_tries: int = 3
    job_retry_delay_seconds: int = 2

    # Organizations (2B)
    default_phone_region: str = "IN"

    # Duplicate detection (2F)
    duplicate_name_threshold: int = Field(default=90, ge=50, le=100)
    duplicate_max_results: int = Field(default=10, ge=1, le=50)

    # Discovery (2H): name of a registered provider. "fake" needs no key and costs nothing.
    discovery_provider: str = "fake"
    # Per-run caps every provider must respect (2I).
    discovery_max_cost_usd: float = Field(default=0.50, ge=0, le=50)
    discovery_max_results: int = Field(default=60, ge=1, le=100)

    # Google Places (2I). The key comes from the environment only. Costs are estimates in USD per
    # request at the SKU the field masks trigger; check them against Google's current pricing.
    google_places_api_key: SecretStr | None = None
    google_places_search_cost_usd: float = Field(default=0.035, ge=0)
    google_places_details_cost_usd: float = Field(default=0.02, ge=0)
    google_places_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    # LLM (3A). Callers ask for a tier; the tier maps to a model here, so switching provider or
    # model is configuration only. "fake" is offline and free.
    llm_provider: str = "fake"
    llm_model_fast: str = "openai/gpt-oss-20b"
    llm_model_smart: str = "openai/gpt-oss-120b"
    # USD per million tokens, for the cost estimate. Check them against the provider's pricing.
    llm_fast_input_usd_per_mtok: float | None = Field(default=0.17, ge=0)
    llm_fast_output_usd_per_mtok: float | None = Field(default=0.36, ge=0)
    llm_smart_input_usd_per_mtok: float | None = Field(default=0.33, ge=0)
    llm_smart_output_usd_per_mtok: float | None = Field(default=0.71, ge=0)
    llm_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    llm_max_attempts: int = Field(default=3, ge=1, le=6)
    groq_api_key: SecretStr | None = None

    # Agent executions (3D): estimated USD a workspace may spend on LLM calls per UTC day.
    # 0 blocks every call. Calls to a model without a configured price count as 0.
    workspace_daily_ai_budget: float = Field(default=1.0, ge=0)

    # Web fetch (4A). Public pages only; see app/integrations/web/fetcher.py.
    # Identify the bot honestly; add a contact URL for site owners, e.g. "(+https://your.site/bot)".
    web_fetch_user_agent: str = "ClientOS-ResearchBot/0.1 (business research; honors robots.txt)"
    web_fetch_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    web_fetch_max_bytes: int = Field(default=2_000_000, ge=10_000, le=20_000_000)
    web_fetch_max_redirects: int = Field(default=5, ge=0, le=10)
    # Minimum seconds between two requests to the same host (robots.txt Crawl-delay can raise it).
    web_fetch_min_interval_seconds: float = Field(default=1.0, ge=0, le=60)
    web_fetch_cache_ttl_hours: float = Field(default=168.0, ge=0)
    web_fetch_allowed_ports: list[int] = Field(default_factory=lambda: [80, 443])
    # Tests only: lets the fetcher reach the local fixture server. Refused in production.
    web_fetch_allow_private_networks: bool = False

    # Search (4B): name of a registered provider. "fake" needs no key and costs nothing.
    search_provider: str = "fake"
    # Most search requests one run may send (retries included), and results asked per query.
    search_max_calls_per_run: int = Field(default=4, ge=1, le=20)
    search_max_results: int = Field(default=10, ge=1, le=20)
    search_timeout_seconds: float = Field(default=15.0, gt=0, le=60)
    # Tavily (4B). The key comes from the environment only. Cost is the pay-as-you-go price of one
    # basic search; the free tier's monthly credits make the real cost 0 until they run out.
    tavily_api_key: SecretStr | None = None
    tavily_cost_per_call_usd: float = Field(default=0.008, ge=0)

    # Organization research (4C-4F).
    # Most pages one run fetches and reads (failed fetches count), all on the organization's domain.
    research_max_pages: int = Field(default=8, ge=1, le=20)
    # Characters of one page's text sent to the model; excerpts are still checked against all of it.
    research_page_max_chars: int = Field(default=12_000, ge=1_000, le=100_000)
    # Research older than this is flagged as stale in the profile (4F).
    research_stale_after_days: int = Field(default=30, ge=1, le=365)
    # With fewer usable claims, classification answers "unknown" without asking the model (4E).
    research_classify_min_claims: int = Field(default=3, ge=1, le=50)
    # After the rule checks, ask the model once per run to spot contradictions the rules miss (4F).
    research_llm_contradiction_check: bool = True

    # Vector store (5A): "qdrant" or "memory" (in-process, tests and offline work).
    vector_store: str = "qdrant"
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    # First part of every collection name; see integrations/vector/base.py for the scheme.
    vector_collection_prefix: str = "clientos"

    # Embeddings (5A): "fake" (offline, deterministic) or "openai" (any OpenAI-compatible API).
    embedding_provider: str = "fake"
    embedding_api_key: SecretStr | None = None
    embedding_api_base: str = "https://api.openai.com/v1"
    embedding_model: str = "text-embedding-3-small"
    # Leave unset to use the model's native size; set it to shorten text-embedding-3 vectors.
    embedding_dimensions: int | None = Field(default=None, ge=8, le=4096)
    embedding_usd_per_mtok: float | None = Field(default=0.02, ge=0)
    embedding_batch_size: int = Field(default=64, ge=1, le=2048)
    embedding_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    embedding_max_attempts: int = Field(default=3, ge=1, le=10)

    # Knowledge base (5B, 5C).
    knowledge_max_upload_bytes: int = Field(default=5_000_000, ge=1_000, le=50_000_000)
    # Target and hard maximum characters per chunk, and characters repeated between neighbours.
    knowledge_chunk_chars: int = Field(default=1_200, ge=200, le=8_000)
    knowledge_chunk_overlap: int = Field(default=150, ge=0, le=2_000)
    # Retrieval: chunks scoring below this cosine similarity are not returned (answerable=false).
    knowledge_min_score: float = Field(default=0.3, ge=0, le=1)
    knowledge_default_k: int = Field(default=5, ge=1, le=50)

    # AI Software Solution Builder (6F, 6J, 6K): opportunity scoring weights (any scale; they are
    # normalized), the guardrail model judge and the proposal language.
    builder_weight_impact: float = Field(default=0.35, ge=0, le=10)
    builder_weight_effort: float = Field(default=0.2, ge=0, le=10)
    builder_weight_confidence: float = Field(default=0.25, ge=0, le=10)
    builder_weight_fit: float = Field(default=0.2, ge=0, le=10)
    # Capability chunks retrieved per inefficiency for the opportunity generator (5C).
    builder_capability_k: int = Field(default=3, ge=1, le=10)
    guardrail_llm_judge: bool = True
    # Proposal PDF export (6L): a Chromium or Chrome binary; empty means look in usual places.
    pdf_chromium_path: str | None = None

    # Outreach (8E-8G). Drafts need the owner's approval before they can be queued (MVP: keep
    # true). Messages longer than these limits (characters, whole message) are trimmed or refused.
    require_approval: bool = True
    outreach_email_max_chars: int = Field(default=1500, ge=300, le=10000)
    outreach_short_max_chars: int = Field(default=700, ge=160, le=4000)
    # Shown as the sender's company when the approved company profile has no "Company name:".
    outreach_company_name: str | None = None
    # Send policy (8G): one first touch per organization per this many days (all channels), at
    # most this many follow-ups, a workspace-wide daily cap, and quiet hours in send_timezone
    # (no sends from quiet_start to quiet_end, local hours).
    send_first_touch_window_days: int = Field(default=30, ge=1, le=365)
    send_max_follow_ups: int = Field(default=2, ge=0, le=10)
    send_daily_cap: int = Field(default=50, ge=1, le=10000)
    send_quiet_start_hour: int = Field(default=20, ge=0, le=23)
    send_quiet_end_hour: int = Field(default=9, ge=0, le=23)
    send_timezone: str = "Asia/Kolkata"

    # Required: no default, so startup fails fast when they are missing.
    database_url: str
    redis_url: str

    @model_validator(mode="after")
    def _require_real_secret_in_production(self) -> Settings:
        if self.app_env == "production" and self.jwt_secret == _DEV_JWT_SECRET:
            raise ValueError("JWT_SECRET must be set to a random value in production")
        if self.app_env == "production" and self.web_fetch_allow_private_networks:
            raise ValueError("WEB_FETCH_ALLOW_PRIVATE_NETWORKS must be false in production")
        if self.knowledge_chunk_overlap >= self.knowledge_chunk_chars // 2:
            raise ValueError("KNOWLEDGE_CHUNK_OVERLAP must be under half of KNOWLEDGE_CHUNK_CHARS")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


def format_settings_error(exc: ValidationError) -> str:
    lines = ["Invalid or missing configuration:"]
    for err in exc.errors():
        name = ".".join(str(p) for p in err["loc"]).upper() or "SETTINGS"
        reason = "is required but not set" if err["type"] == "missing" else err["msg"]
        lines.append(f"  - {name} {reason}")
    lines.append("Copy backend/.env.example to backend/.env and fill in the values.")
    return "\n".join(lines)


def load_settings() -> Settings:
    """Build settings, exiting with a readable message instead of a traceback."""
    try:
        return Settings()  # type: ignore[call-arg]
    except ValidationError as exc:
        print(format_settings_error(exc), file=sys.stderr)
        raise SystemExit(1) from exc


@lru_cache
def get_settings() -> Settings:
    return load_settings()
