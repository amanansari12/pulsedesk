from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "PulseDesk"
    environment: str = "development"

    # Pooled PostgreSQL connection for application traffic.
    database_url: str

    # Direct PostgreSQL connection for Alembic migrations.
    database_url_unpooled: str | None = None

    redis_cache_url: str
    redis_broker_url: str
    taskiq_broker: str = "redis"

    jwt_secret: SecretStr
    webhook_secret_encryption_key: SecretStr | None = None
    sentry_dsn: SecretStr | None = None

    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30

    cors_allowed_origins: list[str] = [
        "http://localhost:3000",
        "http://localhost:5173",
    ]

    rate_limit_per_second: int = 20
    login_rate_limit_attempts: int = 5
    login_rate_limit_window_seconds: int = 60
    rate_limit_window_seconds: int = 1

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def migration_database_url(self) -> str:
        """Return the direct database URL for Alembic migrations."""

        if self.database_url_unpooled:
            return self.database_url_unpooled

        if self.environment.lower() in {"production", "prod"}:
            raise ValueError("DATABASE_URL_UNPOOLED must be configured in production.")

        return self.database_url


settings = Settings()  # type: ignore[call-arg]
