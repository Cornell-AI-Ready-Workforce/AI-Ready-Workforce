import os
from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.owner_database_url import with_owner_password


class MissingDatabaseUrlError(ValueError):
    """Raised at Settings construction when AIW_DATABASE_URL is unset or blank.

    There is deliberately no default database URL: a silent SQLite fallback
    used to create a stray ./aiw.db on any bare import and masked integration
    misconfiguration.
    """

    def __init__(self) -> None:
        super().__init__(
            "AIW_DATABASE_URL must be set (e.g. "
            "postgresql+psycopg://aiw_app:...@localhost:5432/aiw). "
            "No default database URL is provided."
        )


def _bootstrap_token_default() -> str:
    return os.getenv("AIW_AUTH_BOOTSTRAP_TOKEN") or os.getenv("AIW_BOOTSTRAP_TOKEN") or "aiw-bootstrap-dev"


def read_legacy_document_accent() -> str | None:
    """Read the retired look name for runtime and offline bundle inspection."""
    return os.getenv("AIW_LEGACY_DOCUMENT_ACCENT")


def parse_strict_env_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    return None


class Settings(BaseSettings):
    app_name: str = "AI-Ready Workforce Backend"
    api_version: str = "0.7.0"
    schema_version: str = "0.7.0"
    git_sha: str | None = None
    release_tag: str | None = None
    telemetry_enabled: bool = False
    telemetry_otlp_endpoint: str = "http://127.0.0.1:4318"
    telemetry_sample_ratio: float = Field(default=0.1, ge=0, le=1)
    database_url: str = Field(default="", validate_default=True)
    # Phase 2A.5 — separate URL for the migration owner role. Falls back to
    # database_url for dev convenience. Production deploys MUST set both:
    # AIW_DATABASE_URL points at the runtime role (aiw_app, no
    # superuser, no BYPASSRLS); AIW_DATABASE_OWNER_URL points at the
    # role that owns the tables and applies migrations (aiw_owner).
    database_owner_url: str | None = None
    # AWS owner one-shot tasks inject the RDS-managed master password here;
    # _merge_database_owner_password puts it into database_owner_url.
    database_owner_password: str | None = Field(default=None, repr=False)
    database_pool_size: int = Field(default=5, ge=1)
    database_max_overflow: int = Field(default=5, ge=0)
    database_pool_timeout_seconds: float = Field(default=10.0, gt=0)
    database_pool_recycle_seconds: int = Field(default=1800, ge=1)
    database_statement_timeout_ms: int = Field(default=30_000, ge=1)
    database_lock_timeout_ms: int = Field(default=5_000, ge=1)
    database_idle_transaction_timeout_ms: int = Field(default=60_000, ge=1)
    database_application_name: str = Field(default="aiw-api", min_length=1, max_length=63)
    database_isolated_engine_cache_size: int = Field(default=16, ge=1)
    cors_origins: list[str] = ["http://localhost:3000", "http://localhost:3001"]

    jwt_issuer: str = "aiw"
    jwt_audience: str = "aiw-api"
    jwt_active_kid: str = "v1"
    # >= 32 bytes so HS256 meets RFC 7518 §3.2 (PyJWT warns below that).
    jwt_signing_keys: dict[str, str] = {}
    platform_operator_emails: set[str] = Field(default_factory=set)
    platform_operator_email_domain: str | None = None
    platform_operator_password: str | None = None
    assessment_token_secret: str | None = None
    email_provider: str | None = None
    resend_api_key: str | None = None
    email_from: str | None = None
    resend_webhook_secret: str | None = None
    ses_region: str | None = None
    app_base_url: str | None = None
    # WS3/D16: external IRB/protocol consent copy injected by deployment/config.
    # The repo wires the slot but does not author the participant-facing text.
    jwt_default_ttl_seconds: int = 3600
    candidate_session_token_ttl_seconds: int = Field(default=6 * 60 * 60, ge=1)
    auth_bootstrap_token: str = Field(default_factory=_bootstrap_token_default)
    bootstrap_auth_enabled: bool = True
    # Phase 2B.2 — dev portal must be off in production once SSO is live.
    # Defaults to True so local development still works; production deploys
    # must set AIW_DEV_PORTAL_ENABLED=false.
    dev_portal_enabled: bool = True
    # Deployment runtime environment. ``prod``/``production`` turns on the
    # boot-time safety guards (validate_runtime_env) and refuses dev-only
    # conveniences such as HS256 shared-secret id_token verification. Read from
    # AIW_RUNTIME_ENV; defaults to dev so local development stays frictionless.
    runtime_env: str = "dev"
    # Phase 3 — operational tier of this deployment. ``shared`` is the
    # multi-tenant platform; ``dedicated`` is a single-tenant deploy that
    # serves exactly one organization. The tenant_id of the dedicated tenant
    # is read from AIW_DEDICATED_TENANT_ID and seeded by the
    # ``bootstrap_dedicated_tenant.py`` script on first boot.
    deploy_tier: str = "shared"
    dedicated_tenant_id: str | None = None
    dedicated_tenant_slug: str | None = None
    dedicated_tenant_display_name: str | None = None
    synthetic_staging: bool = False

    # WS19 P-7 — study-URL entry. Participants arrive from the recruitment
    # chain (CloudResearch Connect → Qualtrics) carrying pseudonymous Connect
    # IDs; the entry endpoint mints a resumable launch into exactly this
    # tenant/run, resolved from server config and never from the request.
    # The completion pair is surfaced on panel-study debriefs: the redirect
    # URL sends the participant back to Connect for automatic completion
    # capture, and the code (Connect's static project code) is the on-screen
    # fallback that overrides the platform-minted code when set.
    study_entry_tenant_id: str | None = None
    study_entry_run_id: str | None = None
    study_completion_redirect_url: str | None = None
    study_completion_code: str | None = None
    open_entry_org_slug: str | None = None

    @field_validator("database_url")
    @classmethod
    def _require_database_url(cls, value: str) -> str:
        if not value or not value.strip():
            raise MissingDatabaseUrlError()
        return value

    @model_validator(mode="after")
    def _merge_database_owner_password(self) -> "Settings":
        self.database_owner_url = with_owner_password(
            self.database_owner_url,
            self.database_owner_password,
        )
        return self

    @field_validator("synthetic_staging", mode="before")
    @classmethod
    def _parse_synthetic_staging(cls, value: object) -> bool:
        return parse_strict_env_bool(value) is True

    @field_validator("platform_operator_emails")
    @classmethod
    def _normalize_platform_operator_emails(cls, value: set[str]) -> set[str]:
        return {email.strip().lower() for email in value}

    @field_validator("platform_operator_email_domain")
    @classmethod
    def _normalize_platform_operator_email_domain(cls, value: str | None) -> str | None:
        return value.strip().lower() if value is not None else None

    def is_platform_operator_email_domain(self, email: str) -> bool:
        local, _, domain = email.partition("@")
        return bool(local and domain and domain == self.platform_operator_email_domain)

    @model_validator(mode="after")
    def _validate_platform_operator_email_domain(self) -> "Settings":
        if not self.platform_operator_emails:
            return self
        if not self.platform_operator_email_domain:
            raise ValueError("Set AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN when AIW_PLATFORM_OPERATOR_EMAILS is configured.")
        if "@" in self.platform_operator_email_domain or any(
            not self.is_platform_operator_email_domain(email) for email in self.platform_operator_emails
        ):
            raise ValueError("Every address in AIW_PLATFORM_OPERATOR_EMAILS must use AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN.")
        return self

    # Rate-limit store (audit #9). Production requires a Redis/ElastiCache URL
    # so the per-IP window is shared across the API tasks (enforced by
    # runtime_guard); dev/test fall back to an in-process store.
    redis_url: str | None = None
    assessment_public_rate_limit: int = Field(default=60, ge=1)
    trusted_proxy_hops: int = Field(default=0, ge=0)

    worker_poll_interval_seconds: float = 0.2
    worker_concurrency: int = Field(default=1, ge=1, le=64)
    worker_interactive_slots: int = Field(
        default_factory=lambda data: min(2, data["worker_concurrency"] // 2),
    )

    @model_validator(mode="after")
    def _validate_worker_interactive_slots(self) -> "Settings":
        slots = self.worker_interactive_slots
        concurrency = self.worker_concurrency
        if slots < 0:
            raise ValueError("Set AIW_WORKER_INTERACTIVE_SLOTS to a nonnegative integer.")
        if concurrency > 1 and slots >= concurrency:
            raise ValueError(
                f"Set AIW_WORKER_INTERACTIVE_SLOTS lower than AIW_WORKER_CONCURRENCY ({concurrency})."
            )
        if concurrency == 1:
            self.worker_interactive_slots = 0
        return self

    worker_max_attempts_default: int = 3
    worker_retry_base_seconds: float = 2.0
    worker_lease_seconds: float = 120.0
    # Policy cap above the current health-check kill time (about 1,230 s:
    # 600 s slot window, 600 s file window, three 10 s checks).
    # Bounds lease renewal and new provider attempts; not a worst-case job duration.
    worker_job_max_runtime_seconds: float = Field(default=1800.0, gt=0)
    worker_heartbeat_interval_seconds: float = 5.0
    worker_stale_after_seconds: float = 30.0
    worker_heartbeat_retention_seconds: float = 86400.0
    # Refresh liveness while every slot progresses within this freshness window.
    # This freshness window also bounds continuous database recovery attempts.
    # With defaults, LiteLLM calls allow up to 480 s; steps calls allow 600 s and report progress at each call end.
    # The liveness file has its own 600 s window after slot freshness expires (with these defaults).
    worker_heartbeat_file: str = "/tmp/aiw-worker-heartbeat"
    worker_heartbeat_file_stale_after_seconds: float = 600.0
    # Audit #25 — publish job-queue SLO counts (permanently-failed jobs, stale
    # leases) as CloudWatch metrics so an alarm can page. Off in dev/test (no
    # AWS); production sets AIW_CLOUDWATCH_METRICS_ENABLED=true on the worker.
    cloudwatch_metrics_enabled: bool = False
    cloudwatch_metrics_namespace: str = "AIW/JobQueue"
    job_queue_metrics_interval_seconds: float = 60.0
    assessment_autorevoke_interval_seconds: float = Field(default=3600.0, gt=0)
    session_timebox_sweep_interval_seconds: float = Field(default=60.0, gt=0)

    model_provider: str = "litellm"
    model_codesign: str | None = None
    model_assistant: str | None = None
    model_evaluator: str | None = None
    model_feedback_chat: str | None = None
    assistant_max_output_tokens: int = Field(default=65536, ge=1)
    # Provider-owned retry count for timeouts, connection errors, and
    # HTTP 408/409/429 and 5xx. Applied to every agent's completion call. Cross-model
    # fallbacks are barred by policy; this only re-issues the identical request.
    # Callers that own their own retry policy pass max_retries=0, which also
    # disables this.
    provider_num_retries: int = Field(default=2, ge=0)
    # Per-call gateway timeout. Production recorded a 124s turn on 2026-08-26;
    # on 2026-08-31, heavy nine-source turns hit the 120s LiteLLM cap in
    # production, the sealed feedback holdout, and the assistant smoke. Staging
    # is already rolling the matching 240s task-definition override; this
    # default makes it durable.
    provider_request_timeout_seconds: float = 240.0
    # A turn thread holds no database connection while it waits for the provider.
    # Its other work shares the API pool (database_pool_size + database_max_overflow),
    # so raise the pool with this limit (L714).
    assistant_turn_thread_limit: int = Field(default=64, ge=1)
    assistant_turn_request_timeout_seconds: float = 480.0
    generation_request_timeout_seconds: float = 270.0
    litellm_base_url: str | None = None
    litellm_api_key: str | None = None
    embedding_dimensions: int = 64
    managed_secrets_enabled: bool = False
    managed_secrets_required: bool = False
    managed_secrets_region: str | None = None
    jwt_signing_keys_secret_id: str | None = None
    session_artifacts_dir: str | None = None
    session_executor_backend: str = "docker"
    session_executor_runtime_profile: str = "candidate-python-data-v1"
    session_runtime_profiles_dir: str = "deploy/session-runtime/profiles"
    session_executor_docker_binary: str = "docker"
    session_executor_docker_image: str = "aiw-session-runtime:latest"
    session_executor_cpu_limit: str = "1"
    session_executor_memory_limit: str = "512m"
    session_executor_pids_limit: int = 64
    session_executor_timeout_seconds: int = 20
    object_storage_backend: str = "disabled"
    object_storage_local_root: str = ".local/object-storage"
    object_storage_bucket: str = "aiw-operational"
    object_storage_region: str | None = None

    # WS10 A2 / Decision 2 (amended 2026-07-19): raw content is retained
    # INDEFINITELY during the exploration stage — deployed stacks set a
    # far-future floor date that holds the purge run. ISO date, e.g.
    # "2099-12-31". Unset means no floor and per-session TTL governs purge
    # eligibility (kept so tests exercise the real purge path). Revisit with
    # D14.3 before any production (non-pilot) deployment.
    raw_content_retention_floor: str | None = None

    # An operator settings validation error could otherwise print the address list.
    model_config = SettingsConfigDict(env_prefix="AIW_", extra="ignore", hide_input_in_errors=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
