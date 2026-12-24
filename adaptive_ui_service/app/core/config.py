# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from adaptive_ui_service.app.models.llm_provider import LlmProvider


class Settings(BaseSettings):
    app_name: str = "Adaptive UI Service"
    app_version: str = "0.1.0"
    environment: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000
    openproject_url: str = "http://localhost:3000"
    openproject_origin: str = "http://localhost:3000"
    openproject_api_token: str = ""
    # Edits are sent with the user's own login, taken from this cookie (T7.4).
    openproject_session_cookie: str = "_open_project_session"
    # Edits and undos one user may make through components in a minute.
    edit_rate_limit: int = Field(default=30, ge=1)
    # Shared with OpenProject, which signs the logged-in user's id for the widget.
    adaptive_ui_shared_secret: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    gemini_timeout: float = 30.0
    # "low" cut Gemini 3.5 Flash-Lite's median latency by about a third with the same
    # answers (T5.9); empty sends no reasoning_effort.
    gemini_reasoning_effort: str | None = "low"
    # Fallback providers after GEMINI_*, as a JSON list of objects with name,
    # base_url, api_key, model and optional timeout. Tried in order.
    llm_providers: list[LlmProvider] = Field(default_factory=list)
    # How long a rate-limited or failing provider rests when it gives no
    # Retry-After. A rejected key rests for at least 10 minutes.
    llm_cooldown_seconds: float = Field(default=60.0, ge=0.0)
    # A 429 or 503 is retried on the same provider with exponential backoff and
    # jitter before the next provider is tried. A retry is only made while it
    # ends within llm_retry_budget_seconds of the start of the request.
    llm_max_retries: int = Field(default=2, ge=0)
    llm_retry_base_seconds: float = Field(default=0.5, ge=0.0)
    llm_retry_max_delay_seconds: float = Field(default=4.0, ge=0.0)
    llm_retry_budget_seconds: float = Field(default=15.0, ge=0.0)
    intent_confidence_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    # Each retry is another model call, which counts against free-tier limits.
    intent_validation_max_retries: int = Field(default=1, ge=0)
    embedding_model_name: str = "sentence-transformers/all-MiniLM-L6-v2"
    index_dir: Path = Path(__file__).resolve().parents[2] / "data" / "index"
    fast_path_threshold: float = Field(default=0.85, ge=0.0, le=1.0)
    fast_path_candidate_k: int = Field(default=10, ge=1)
    # A match below the threshold is still accepted when the language model chose
    # the same capability and retrieval ranks it in its top k with this score.
    fast_path_agreement_top_k: int = Field(default=5, ge=0)
    fast_path_agreement_min_score: float = Field(default=0.5, ge=0.0, le=1.0)
    # Skip the language model when retrieval alone is confident: the top match
    # reaches the threshold and leads the runner-up by at least this margin.
    fast_path_skip_llm: bool = True
    fast_path_skip_llm_min_margin: float = Field(default=0.05, ge=0.0, le=1.0)
    # Slow path: when the fast path misses, a small agent adapts an existing
    # capability. It ends after this many failed attempts or model calls.
    slow_path_enabled: bool = True
    slow_path_max_retries: int = Field(default=3, ge=0)
    slow_path_max_turns: int = Field(default=6, ge=1)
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
