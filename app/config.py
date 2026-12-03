from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_api_key: str = Field(..., min_length=1)
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_model: str = "openai/gpt-4o-mini"
    llm_timeout_seconds: float = 60.0
    llm_max_concurrent: int = 5

    booking_service_url: str = "http://booking-service:8671"
    booking_service_timeout_seconds: float = 10.0

    rate_limit: str = "10/minute"
    rate_limit_retry_after_seconds: int = 60

    app_host: str = "0.0.0.0"
    app_port: int = 8000
    log_level: str = "INFO"

    @field_validator("llm_api_key")
    @classmethod
    def api_key_not_placeholder(cls, value: str) -> str:
        if value.strip() in {"", "your-api-key-here"}:
            raise ValueError("LLM_API_KEY must be set to a real API key")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
