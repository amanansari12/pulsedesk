from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "PulseDesk"
    environment: str = "development"

    database_url: str

    redis_cache_url: str
    redis_broker_url: str
    taskiq_broker: str = "redis"

    # JWT signing secret. SecretStr prevents accidental exposure in representations.
    jwt_secret: SecretStr

    # Encryption key used to protect webhook signing secrets.
    webhook_secret_encryption_key: SecretStr | None = None

    # Optional Sentry DSN for error tracking across API, worker, and scheduler.
    sentry_dsn: SecretStr | None = None

    # Authentication token lifetimes.
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30

    cors_allowed_origins: list[str] = [
        "http://localhost:3000",
        "http://localhost:5173",
    ]

    # Rate limiting configuration.
    rate_limit_per_second: int = 20
    login_rate_limit_attempts: int = 5
    login_rate_limit_window_seconds: int = 60
    rate_limit_window_seconds: int = 1

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()  # type: ignore[call-arg]
