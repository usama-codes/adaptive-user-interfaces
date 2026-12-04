from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Adaptive UI Service"
    app_version: str = "0.1.0"
    environment: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000
    openproject_url: str = "http://localhost:3000"
    openproject_origin: str = "http://localhost:3000"
    openproject_api_token: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    gemini_timeout: float = 30.0
    intent_confidence_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    intent_validation_max_retries: int = Field(default=2, ge=0)
    embedding_model_name: str = "sentence-transformers/all-MiniLM-L6-v2"
    index_dir: Path = Path(__file__).resolve().parents[2] / "data" / "index"
    fast_path_threshold: float = Field(default=0.85, ge=0.0, le=1.0)
    fast_path_candidate_k: int = Field(default=10, ge=1)
    database_url: str = (
        "postgresql+asyncpg://adaptive_ui:adaptive_ui@localhost:5433/adaptive_ui"
    )

    model_config = SettingsConfigDict(
        env_file="adaptive_ui_service/.env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        env_ignore_empty=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
