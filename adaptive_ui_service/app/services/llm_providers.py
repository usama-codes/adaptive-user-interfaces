# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Language-model providers for normalization and the slow path, tried in order.

Every provider speaks the OpenAI-compatible chat completions API and must support
forced tool calls (Gemini, Groq, OpenRouter and others do). A 429 or 503 is
retried on the same provider with backoff while the request's retry budget
lasts. When a provider is still rate limited, out of quota or down, it rests for
a while and the next one is used.
"""

from __future__ import annotations

import asyncio
import random
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from loguru import logger
from pydantic import SecretStr

from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.models.llm_provider import LlmProvider

# A rejected key or exhausted quota will not recover within a minute.
AUTH_FAILURE_COOLDOWN_SECONDS = 600.0
MAX_COOLDOWN_SECONDS = 3600.0
RETRYABLE_STATUS_CODES = frozenset({429, 503})
_sleep = asyncio.sleep


@dataclass
class LlmUsage:
    """The model calls of one request: who answered, how many retries it took,
    and until when a retry may still end."""

    deadline: float
    answers: list[tuple[str, int]] = field(default_factory=list)

    @property
    def providers(self) -> list[str]:
        return [name for name, _retries in self.answers]

    @property
    def retries(self) -> int:
        return sum(retries for _name, retries in self.answers)

    def remaining_seconds(self) -> float:
        return max(self.deadline - time.monotonic(), 0.0)


_usage: ContextVar[LlmUsage | None] = ContextVar("llm_usage", default=None)


def start_request(settings: Settings) -> LlmUsage:
    """Give the current request a fresh retry budget and usage record."""
    usage = LlmUsage(deadline=time.monotonic() + settings.llm_retry_budget_seconds)
    _usage.set(usage)
    return usage


def _current_usage(settings: Settings) -> LlmUsage:
    usage = _usage.get()
    if usage is None:
        return LlmUsage(deadline=time.monotonic() + settings.llm_retry_budget_seconds)
    return usage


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
                reasoning_effort=settings.gemini_reasoning_effort or None,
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


def _backoff_seconds(
    response: httpx.Response, attempt: int, settings: Settings
) -> float:
    retry_after = _retry_after_seconds(response)
    if retry_after is not None:
        return retry_after
    ceiling = min(
        settings.llm_retry_max_delay_seconds,
        settings.llm_retry_base_seconds * 2**attempt,
    )
    return ceiling / 2 + random.uniform(0, ceiling / 2)


async def post_chat(
    client: httpx.AsyncClient,
    provider: LlmProvider,
    body: dict[str, Any],
    settings: Settings,
) -> httpx.Response:
    """POST one chat completion to `provider` and return its 2xx response.

    A 429 or 503 is retried up to `llm_max_retries` times, waiting with
    exponential backoff and jitter, or the provider's Retry-After, as long as
    the wait is at most llm_retry_max_delay_seconds and ends within the
    request's retry budget.
    Any other error, or a retryable one that cannot wait, is raised.
    """
    usage = _current_usage(settings)
    retries = 0
    while True:
        response = await client.post(
            provider.endpoint,
            headers={"Authorization": f"Bearer {provider.api_key.get_secret_value()}"},
            json={
                **body,
                "model": provider.model,
                **(
                    {"reasoning_effort": provider.reasoning_effort}
                    if provider.reasoning_effort
                    else {}
                ),
            },
        )
        if response.status_code in RETRYABLE_STATUS_CODES:
            delay = _backoff_seconds(response, retries, settings)
            if (
                retries < settings.llm_max_retries
                and delay <= settings.llm_retry_max_delay_seconds
                and delay <= usage.remaining_seconds()
            ):
                retries += 1
                logger.bind(
                    provider=provider.name,
                    model=provider.model,
                    status_code=response.status_code,
                    retry=retries,
                    delay_seconds=round(delay, 3),
                ).info("llm_provider_retry")
                await _sleep(delay)
                continue
        response.raise_for_status()
        usage.answers.append((provider.name, retries))
        logger.bind(provider=provider.name, model=provider.model, retries=retries).info(
            "llm_provider_answered"
        )
        return response


class LlmUnavailableError(Exception):
    """Every configured provider failed or none is configured."""


def log_provider_failure(
    provider: LlmProvider, error: Exception, cooldown: float | None
) -> None:
    logger.bind(
        provider=provider.name,
        model=provider.model,
        error=type(error).__name__,
        status_code=(
            error.response.status_code
            if isinstance(error, httpx.HTTPStatusError)
            else None
        ),
        cooldown_seconds=cooldown,
    ).warning("llm_provider_failed")


async def complete_chat(settings: Settings, body: dict[str, Any]) -> dict[str, Any]:
    """Send one chat completion request to the first provider that answers.

    `body` is the request without `model`; each provider adds its own. Failing
    providers rest like in normalization. Raises LlmUnavailableError when no
    provider answers with a JSON object.
    """
    providers = configured_providers(settings)
    last_error: Exception | None = None
    for provider_key, provider in provider_pool.ordered(providers):
        timeout = (
            provider.timeout
            if provider.timeout is not None
            else settings.gemini_timeout
        )
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await post_chat(client, provider, body, settings)
                payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("Chat completion response is not an object")
        except (httpx.HTTPError, ValueError) as error:
            last_error = error
            cooldown = cooldown_for(error, settings.llm_cooldown_seconds)
            if cooldown is not None:
                provider_pool.rest(provider_key, cooldown)
            log_provider_failure(provider, error, cooldown)
            continue
        return payload

    raise LlmUnavailableError("No language-model provider answered") from last_error
