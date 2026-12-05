"""Language-model providers for intent normalization, tried in order.

Every provider speaks the OpenAI-compatible chat completions API and must support
forced tool calls (Gemini, Groq, OpenRouter and others do). When one is rate
limited, out of quota or down, it rests for a while and the next one is used.
"""

from __future__ import annotations

import time
from email.utils import parsedate_to_datetime

import httpx
from pydantic import SecretStr

from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.models.llm_provider import LlmProvider

# A rejected key or exhausted quota will not recover within a minute.
AUTH_FAILURE_COOLDOWN_SECONDS = 600.0
MAX_COOLDOWN_SECONDS = 3600.0


def configured_providers(settings: Settings) -> list[LlmProvider]:
    """GEMINI_* first, when it has a key, then LLM_PROVIDERS in order."""
    providers: list[LlmProvider] = []
    if settings.gemini_api_key:
        providers.append(
            LlmProvider(
                name="gemini",
                base_url=settings.gemini_base_url,
                api_key=SecretStr(settings.gemini_api_key),
                model=settings.gemini_model,
            )
        )
    providers.extend(
        provider
        for provider in settings.llm_providers
        if provider.api_key.get_secret_value()
    )
    return providers


def _provider_key(index: int, provider: LlmProvider) -> str:
    # Two entries may share a name, for example two keys for one service.
    return f"{index}:{provider.name}:{provider.model}"


class ProviderPool:
    """Remembers which providers are resting after a failure."""

    def __init__(self) -> None:
        self._resting_until: dict[str, float] = {}

    def reset(self) -> None:
        self._resting_until.clear()

    def ordered(self, providers: list[LlmProvider]) -> list[tuple[str, LlmProvider]]:
        """Providers to try, in order. Resting ones are skipped unless all are
        resting; then the one that recovers first is tried."""
        now = time.monotonic()
        keyed = [
            (_provider_key(index, provider), provider)
            for index, provider in enumerate(providers)
        ]
        ready = [item for item in keyed if self._resting_until.get(item[0], 0) <= now]
        if ready or not keyed:
            return ready
        return [min(keyed, key=lambda item: self._resting_until[item[0]])]

    def rest(self, key: str, seconds: float) -> None:
        self._resting_until[key] = time.monotonic() + min(seconds, MAX_COOLDOWN_SECONDS)


provider_pool = ProviderPool()


def _retry_after_seconds(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if not value:
        return None
    try:
        return max(float(value), 0.0)
    except ValueError:
        pass
    try:
        retry_at = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(retry_at.timestamp() - time.time(), 0.0)


def cooldown_for(error: Exception, default_seconds: float) -> float | None:
    """How long a provider should rest after this error, or None when the
    error does not say anything about the provider's health."""
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if status == 429:
            retry_after = _retry_after_seconds(error.response)
            return default_seconds if retry_after is None else retry_after
        if status in (401, 402, 403):
            return max(default_seconds, AUTH_FAILURE_COOLDOWN_SECONDS)
        if status >= 500:
            return default_seconds
        return None
    if isinstance(error, httpx.TransportError):
        return default_seconds
    return None
