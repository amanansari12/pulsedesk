from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "PulseDesk"
    environment: str = "development"

    database_url: str
    redis_url: str

    # JWT signing secret. SecretStr prevents accidental exposure in representations.
    jwt_secret: SecretStr

    # Authentication token lifetimes.
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()  # type: ignore[call-arg]
