from functools import lru_cache

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PLACEHOLDER_SECRET = "replace-with-secret-of-at-least-32-characters"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    app_name: str = "GrowthOS AI"
    api_v1_prefix: str = "/api/v1"
    secret_key: str = PLACEHOLDER_SECRET
    database_url: str = "postgresql+psycopg://user:password@localhost:5432/growthos"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30
    password_reset_expire_minutes: int = 60
    email_verification_expire_hours: int = 48
    frontend_origin: str = "http://localhost:3000"
    cors_origins: str = ""  # extra allowed origins, comma-separated
    email_provider: str = ""  # "resend" | "" (console provider, nothing is sent)
    email_api_key: str = ""
    email_from: str = ""
    registration_enabled: bool = True
    rate_limit_enabled: bool = True
    login_rate_limit: int = 10  # attempts per window, per client IP
    rate_limit_window_seconds: int = 60
    # AI. provider: "openai" | "mock" | "" (unset => generation returns 503).
    ai_provider: str = ""
    openai_api_key: str = ""
    openai_model: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    ai_timeout_seconds: float = 60.0
    ai_daily_limit_per_workspace: int = 50
    ai_generate_rate_limit: int = 10  # per client IP per window
    events_track_rate_limit: int = 120  # intent events per client IP per window
    pixel_ip_rate_limit: int = 120  # public pixel requests per client IP per window
    pixel_key_rate_limit: int = 1200  # public pixel requests per workspace per window
    # Optional pricing (USD per 1M tokens). Cost is stored as null when unset; never guessed.
    ai_input_cost_per_1m: float | None = None
    ai_output_cost_per_1m: float | None = None
    # Research: provider "mock" (dev only, clearly fake sources) or "" (disabled until a real provider is chosen).
    research_provider: str = ""
    research_rate_limit: int = 10
    # --- Integrations (Phase 4) ---
    # Only providers listed here can be connected or published through. Add one only after its API access,
    # scopes and app review are verified. "mock" is refused in production.
    enabled_providers: str = ""
    oauth_redirect_base_url: str = "http://localhost:8000"  # public base URL of this API; redirect URIs are built from it
    oauth_state_ttl_seconds: int = 600
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt provider tokens at rest. Required in production.
    token_encryption_key: str = ""
    webhook_secrets: dict[str, str] = {}  # provider -> shared secret, e.g. WEBHOOK_SECRETS='{"mock":"..."}'
    webhook_tolerance_seconds: int = 300
    webhook_rate_limit: int = 120
    # Background work: "inline" runs jobs in-process (dev/tests); "celery" sends them to the Celery worker.
    task_backend: str = "inline"
    redis_url: str = "redis://localhost:6379/0"
    publish_max_attempts: int = 5
    publish_lease_seconds: int = 600
    token_refresh_ahead_seconds: int = 86400
    # --- Analytics, exports, storage, ops (Phase 5) ---
    analytics_lookback_days: int = 30
    analytics_sync_interval_hours: int = 6
    analytics_sync_rate_limit: int = 10
    export_expire_hours: int = 24
    export_max_rows: int = 50000
    export_rate_limit: int = 10
    storage_backend: str = "local"  # local (dev) | s3 (any S3-compatible service)
    storage_local_dir: str = "./var/storage"
    storage_endpoint: str = ""
    storage_bucket: str = "growthos-assets"
    storage_region: str = "us-east-1"
    storage_access_key_id: str = ""
    storage_secret_access_key: str = ""
    # Public https base of the bucket/CDN (e.g. https://pub-xxxx.r2.dev or https://cdn.example.com). Required for uploads.
    storage_public_base_url: str = ""
    media_max_bytes: int = 5_000_000
    upload_rate_limit: int = 20  # uploads per client IP per window
    upload_expire_seconds: int = 300
    max_request_bytes: int = 1_000_000
    metrics_token: str = ""  # enables GET /metrics when set
    # Whether the person who submitted content may approve it themselves.
    allow_self_approval: bool = True
    # Interactive docs: always on outside production.
    docs_enabled: bool | None = None

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, v: str) -> str:
        # Hosts such as Render provide postgres:// or postgresql://; we use the psycopg 3 driver.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @model_validator(mode="after")
    def _check_production_secrets(self):
        if self.app_env == "production":
            if self.secret_key == PLACEHOLDER_SECRET or len(self.secret_key) < 32:
                raise ValueError("SECRET_KEY must be set to a strong value in production")
            if not self.token_encryption_key:
                raise ValueError("TOKEN_ENCRYPTION_KEY must be set in production")
            if "mock" in self.enabled_provider_list:
                raise ValueError("The mock provider cannot be enabled in production")
        return self

    @property
    def enabled_provider_list(self) -> list[str]:
        return [p.strip().lower() for p in self.enabled_providers.split(",") if p.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def show_docs(self) -> bool:
        return self.docs_enabled if self.docs_enabled is not None else not self.is_production


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
