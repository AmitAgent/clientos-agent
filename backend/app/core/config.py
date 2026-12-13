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
    # Request hardening (14F): failed logins per email and per client address in a window, and
    # the largest request body accepted (uploads keep their own lower limits).
    login_max_attempts: int = Field(default=5, ge=1, le=100)
    login_window_seconds: int = Field(default=900, ge=10, le=86400)
    max_request_bytes: int = Field(default=12_000_000, ge=10_000, le=100_000_000)
    git_sha: str = "unknown"
    # Field encryption (15C): comma-separated Fernet keys, the first one encrypts. See
    # app/core/crypto.py. Required in production; a fixed development key is used otherwise.
    field_encryption_keys: SecretStr = SecretStr("")
    # Privacy retention (15C): personal data of organizations that declined, or whose lead was
    # lost, is erased this many days later. Suppression entries are kept.
    declined_retention_days: int = Field(default=180, ge=7, le=3650)
    # Rate limits and circuit breakers (15D). Requests per minute per signed-in user (or client
    # address); "expensive" routes start AI or provider work and have a lower limit.
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = Field(default=600, ge=1, le=100_000)
    rate_limit_expensive_per_minute: int = Field(default=30, ge=1, le=10_000)
    rate_limit_webhook_per_minute: int = Field(default=1200, ge=1, le=100_000)
    circuit_failure_threshold: int = Field(default=5, ge=1, le=100)
    circuit_reset_seconds: float = Field(default=60.0, ge=1, le=3600)
    # Observability (15E). SENTRY_DSN turns on error tracking. METRICS_TOKEN protects GET
    # /metrics (required in production, where /metrics is off without it). Alerts go to the
    # workspace's owners and admins in the app and by email to ALERT_EMAILS.
    sentry_dsn: SecretStr = SecretStr("")
    metrics_token: SecretStr = SecretStr("")
    alert_emails: str = ""
    alert_bounce_rate: float = Field(default=0.05, gt=0, le=1)
    alert_bounce_min_sent: int = Field(default=20, ge=1, le=100_000)
    alert_budget_fraction: float = Field(default=0.8, gt=0, le=1)
    alert_job_failures_per_hour: int = Field(default=10, ge=1, le=10_000)
    # Audit log (15B): entries older than this are removed by the worker's nightly purge.
    audit_retention_days: int = Field(default=730, ge=30, le=3650)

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

    # Email (9A-9H). A channel's provider picks the adapter: smtp (Mailpit in development, or any
    # SMTP server), ses (Amazon SES, 9B) or fake (tests). Outside production every recipient must
    # match ALLOWED_RECIPIENTS: comma-separated addresses or @domains (subdomains included).
    allowed_recipients: str = ""
    # Where unsubscribe links point: the backend's public URL (9D).
    public_base_url: str = "http://127.0.0.1:8000"
    # Postal address shown in every email footer (9D); required by anti-spam law in many places.
    email_footer_address: str | None = None
    smtp_host: str = "127.0.0.1"
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = False
    smtp_ssl: bool = False
    smtp_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    # Amazon SES (9B). Credentials come from AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY or any
    # other boto3 credential source; nothing here holds a secret.
    ses_region: str = "ap-south-1"
    ses_configuration_set: str | None = None
    ses_max_send_rate: float = Field(default=1.0, gt=0, le=500)  # messages per second
    # SNS topics allowed to post bounce, complaint, delivery and inbound events (9E, 9G). Empty:
    # the webhook refuses everything.
    ses_sns_topic_arns: str = ""
    # Easy DKIM tokens from the SES console, comma-separated, for the DNS checker (9F).
    ses_dkim_tokens: str = ""
    # Bounces (9E): this many soft bounces for one address suppress it.
    email_soft_bounce_limit: int = Field(default=3, ge=1, le=20)
    # Address validation (9C): MX results are cached this long; DNS lookups time out after this.
    email_mx_cache_ttl_seconds: int = Field(default=86400, ge=60)
    email_dns_timeout_seconds: float = Field(default=3.0, gt=0, le=30)
    # Inbound (9G): Mailpit's API, polled by `make mail-ingest` in development.
    mailpit_api_url: str = "http://127.0.0.1:8025"
    # Deliverability (9H): over the last N days per sending domain, at least min_sample sends,
    # pause when the bounce or complaint rate is above these. Warm-up: daily caps by day of
    # sending (the last value holds after that).
    deliverability_window_days: int = Field(default=7, ge=1, le=90)
    deliverability_min_sample: int = Field(default=20, ge=1)
    deliverability_bounce_rate_max: float = Field(default=0.05, gt=0, le=1)
    deliverability_complaint_rate_max: float = Field(default=0.001, gt=0, le=1)
    email_warmup_caps: str = "20,40,80,150,300,500"

    # WhatsApp (10A-10D), Meta WhatsApp Cloud API. A whatsapp channel with provider
    # ``meta_cloud`` sends from WHATSAPP_PHONE_NUMBER_ID (or its own settings.phone_number_id).
    # Outside production a WhatsApp recipient must also be in ALLOWED_RECIPIENTS (+E.164).
    whatsapp_access_token: SecretStr | None = None
    # The Meta app secret: every webhook POST must carry its HMAC (X-Hub-Signature-256).
    whatsapp_app_secret: SecretStr | None = None
    # Echoed back when Meta verifies the webhook (GET hub.verify_token).
    whatsapp_verify_token: SecretStr | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_business_account_id: str | None = None
    whatsapp_graph_url: str = "https://graph.facebook.com/v21.0"
    whatsapp_timeout_seconds: float = Field(default=15.0, gt=0, le=60)
    # Free-form messages only within this many hours of the contact's last message (10C).
    whatsapp_service_window_hours: int = Field(default=24, ge=1, le=24)
    # SMS (17A). The DLT principal entity id travels with every message; each SMS channel's
    # sender_address is its registered header (sender id). Inbound replies and delivery
    # receipts arrive at /webhooks/sms/{provider} with X-SMS-Webhook-Secret.
    sms_dlt_entity_id: str = ""
    # Recorded on each sent SMS (log data ``cost_inr``) for cost tracking (19B); set it to the
    # provider's rate per 160-character part.
    sms_cost_inr: float = Field(default=0.25, ge=0)
    sms_webhook_secret: SecretStr = SecretStr("")
    # Facebook Messenger and Instagram (17D), through the Meta app of 10A (same app secret).
    # Replies are allowed only inside META_REPLY_WINDOW_HOURS of the person's last message.
    meta_page_access_token: SecretStr | None = None
    meta_page_id: str = ""
    meta_instagram_account_id: str = ""
    meta_reply_window_hours: int = Field(default=24, ge=1, le=168)
    # Cost tracking (19B): rates for messages whose provider bills per message or minute. Each
    # is recorded in its own currency; nothing is converted.
    email_cost_usd: float = Field(default=0.0001, ge=0)  # Amazon SES, per message
    whatsapp_cost_inr: float = Field(default=0.78, ge=0)  # India marketing rate; check Meta
    voice_cost_inr_per_minute: float = Field(default=3.5, ge=0)
    # Voice (16A-16F). Off until the decision record (docs/decisions/voice-provider.md) is signed
    # and counsel has verified V1-V8. VOICE_PROVIDER picks the adapter (fake in tests). Calls are
    # allowed only inside the calling window on the listed weekdays (0 = Monday), in
    # SEND_TIMEZONE; at most VOICE_DAILY_CAP calls a day per workspace; one attempt per contact
    # every VOICE_RETRY_DAYS unless they asked for a callback; promotional calls to a number
    # without explicit consent need a DND scrub newer than VOICE_DND_MAX_AGE_DAYS. Transfers go
    # to VOICE_TRANSFER_NUMBER (the owner). Recordings are deleted after
    # VOICE_RECORDING_RETENTION_DAYS.
    voice_enabled: bool = False
    voice_provider: str = "fake"
    voice_from_number: str = ""
    voice_transfer_number: str = ""
    voice_call_start_hour: int = Field(default=10, ge=0, le=23)
    voice_call_end_hour: int = Field(default=19, ge=1, le=24)
    voice_call_weekdays: str = "0,1,2,3,4,5"
    voice_daily_cap: int = Field(default=20, ge=0, le=10_000)
    voice_retry_days: int = Field(default=3, ge=0, le=90)
    voice_dnd_max_age_days: int = Field(default=7, ge=1, le=90)
    voice_max_call_seconds: int = Field(default=300, ge=30, le=3600)
    voice_recording_retention_days: int = Field(default=90, ge=1, le=3650)
    voice_webhook_secret: SecretStr = SecretStr("")

    @property
    def voice_weekday_set(self) -> set[int]:
        return {int(d) for d in self.voice_call_weekdays.split(",") if d.strip().isdigit()}

    # Conversation intelligence (11A-11G). Classifications below the confidence threshold are
    # marked for review (and, unless they are an opt-out, decline or complaint, treated as a
    # question). The rolling summary is rewritten every N new messages. The reply agent's context
    # fits this many tokens and shows the last K messages and up to k knowledge chunks. Autonomy
    # is draft_only in the MVP: every reply waits for the owner's approval.
    conversation_classify_min_confidence: float = Field(default=0.6, ge=0, le=1)
    conversation_summary_every: int = Field(default=6, ge=1, le=100)
    conversation_context_tokens: int = Field(default=3000, ge=500, le=32000)
    conversation_context_messages: int = Field(default=8, ge=1, le=50)
    conversation_knowledge_k: int = Field(default=4, ge=0, le=10)
    conversation_autonomy: Literal["draft_only"] = "draft_only"

    # Human intervention (12A-12G). Owner notification emails go through this email provider
    # (smtp: Mailpit in development; ses; fake in tests) from this address; they are not outreach,
    # so prospect suppression and the send policy do not apply. Links in them point at the
    # dashboard (app_base_url). Realtime tickets (WebSocket sign-in) last this many seconds. Demo
    # reminders arrive this many hours before the demo.
    notify_email_provider: str = "smtp"
    notify_from_address: str = "clientos@localhost"
    notify_from_name: str = "ClientOS AI"
    app_base_url: str = "http://localhost:3000"
    realtime_ticket_seconds: int = Field(default=60, ge=10, le=600)
    demo_reminder_hours: int = Field(default=24, ge=1, le=168)

    # Orchestration (13A-13E). Pipeline runs checkpoint their graph state to Postgres (the
    # DATABASE_URL database; LangGraph keeps its own checkpoint tables). At most this many runs of
    # a workspace are queued or running at once. Research below this profile confidence, or
    # with fewer claims backed by a source than the minimum, waits for a person.
    pipeline_max_concurrent_runs: int = Field(default=2, ge=1, le=5)
    pipeline_min_research_confidence: float = Field(default=0.3, ge=0, le=1)
    pipeline_min_backed_claims: int = Field(default=1, ge=0, le=50)

    # Required: no default, so startup fails fast when they are missing.
    database_url: str
    redis_url: str

    @property
    def alert_email_list(self) -> list[str]:
        return [e.strip().lower() for e in self.alert_emails.split(",") if e.strip()]

    @model_validator(mode="after")
    def _require_real_secret_in_production(self) -> Settings:
        if self.app_env == "production" and self.jwt_secret == _DEV_JWT_SECRET:
            raise ValueError("JWT_SECRET must be set to a random value in production")
        if self.app_env == "production" and not self.field_encryption_keys.get_secret_value():
            raise ValueError("FIELD_ENCRYPTION_KEYS must be set in production")
        if self.app_env == "production" and self.web_fetch_allow_private_networks:
            raise ValueError("WEB_FETCH_ALLOW_PRIVATE_NETWORKS must be false in production")
        if self.knowledge_chunk_overlap >= self.knowledge_chunk_chars // 2:
            raise ValueError("KNOWLEDGE_CHUNK_OVERLAP must be under half of KNOWLEDGE_CHUNK_CHARS")
        return self

    @staticmethod
    def _split(value: str) -> list[str]:
        return [v.strip() for v in value.split(",") if v.strip()]

    @property
    def allowed_recipient_list(self) -> list[str]:
        return [v.lower() for v in self._split(self.allowed_recipients)]

    @property
    def ses_topic_arn_list(self) -> list[str]:
        return self._split(self.ses_sns_topic_arns)

    @property
    def ses_dkim_token_list(self) -> list[str]:
        return self._split(self.ses_dkim_tokens)

    @property
    def warmup_cap_list(self) -> list[int]:
        return [int(v) for v in self._split(self.email_warmup_caps)] or [500]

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
