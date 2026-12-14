# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import json

import httpx
import pytest
import respx

from adaptive_ui_service.app.core import exceptions
from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.services import llm_providers, normalization_service

GEMINI_URL = "https://gemini.test/v1beta/openai/chat/completions"
GROQ_URL = "https://groq.test/openai/v1/chat/completions"
OPENROUTER_URL = "https://openrouter.test/api/v1/chat/completions"
USER_CONTEXT = {
    "capabilities": [{"id": "column_hide_assignee"}],
    "destinations": ["work_packages"],
}
INTENT = {
    "action": "hide",
    "target_capability_id": "column_hide_assignee",
    "destination": None,
    "confidence": 0.9,
    "clarification_question": None,
}


def _ok() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "normalize_intent",
                                    "arguments": json.dumps(INTENT),
                                }
                            }
                        ]
                    }
                }
            ]
        },
    )


def _settings(**overrides) -> Settings:
    values = {
        "gemini_api_key": "gemini-key",
        "gemini_model": "gemini-test",
        "gemini_base_url": "https://gemini.test/v1beta/openai/",
        "llm_providers": [
            {
                "name": "groq",
                "base_url": "https://groq.test/openai/v1",
                "api_key": "groq-key",
                "model": "llama-test",
            },
            {
                "name": "openrouter",
                "base_url": "https://openrouter.test/api/v1/",
                "api_key": "openrouter-key",
                "model": "router-test",
                "timeout": 5,
            },
        ],
        "llm_cooldown_seconds": 60,
        "intent_validation_max_retries": 0,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def use_settings(monkeypatch: pytest.MonkeyPatch):
    def apply(**overrides) -> Settings:
        settings = _settings(**overrides)
        monkeypatch.setattr(
            normalization_service.config, "get_settings", lambda: settings
        )
        return settings

    return apply


async def _normalize() -> dict:
    return await normalization_service.normalize_intent(
        "hide the assignee column", USER_CONTEXT
    )


def test_providers_are_gemini_then_the_list_in_order() -> None:
    providers = llm_providers.configured_providers(_settings())

    assert [provider.name for provider in providers] == [
        "gemini",
        "groq",
        "openrouter",
    ]
    assert providers[2].endpoint == OPENROUTER_URL
    assert providers[2].timeout == 5


def test_providers_skip_missing_keys() -> None:
    providers = llm_providers.configured_providers(
        _settings(
            gemini_api_key="",
            llm_providers=[
                {
                    "name": "empty",
                    "base_url": "https://empty.test",
                    "api_key": "",
                    "model": "m",
                }
            ],
        )
    )

    assert providers == []


def test_llm_providers_are_read_from_json_in_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "LLM_PROVIDERS",
        json.dumps(
            [
                {
                    "name": "groq",
                    "base_url": "https://groq.test/openai/v1",
                    "api_key": "groq-key",
                    "model": "llama-test",
                }
            ]
        ),
    )

    settings = Settings(_env_file=None)

    assert [provider.name for provider in settings.llm_providers] == ["groq"]
    assert "groq-key" not in repr(settings.llm_providers)


@pytest.mark.asyncio
@respx.mock
async def test_rate_limited_provider_is_skipped_until_it_recovers(
    use_settings,
) -> None:
    use_settings()
    gemini = respx.post(GEMINI_URL).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "30"})
    )
    groq = respx.post(GROQ_URL).mock(return_value=_ok())

    assert await _normalize() == INTENT
    assert await _normalize() == INTENT

    assert gemini.call_count == 1
    assert groq.call_count == 2
    assert groq.calls[0].request.headers["Authorization"] == "Bearer groq-key"
    assert json.loads(groq.calls[0].request.content)["model"] == "llama-test"


@pytest.mark.asyncio
@respx.mock
async def test_reasoning_effort_is_sent_only_to_providers_that_set_it(
    use_settings,
) -> None:
    use_settings()
    gemini = respx.post(GEMINI_URL).mock(return_value=httpx.Response(503))
    groq = respx.post(GROQ_URL).mock(return_value=_ok())

    assert await _normalize() == INTENT

    assert json.loads(gemini.calls[0].request.content)["reasoning_effort"] == "low"
    assert "reasoning_effort" not in json.loads(groq.calls[0].request.content)


@pytest.mark.asyncio
@respx.mock
async def test_an_empty_gemini_reasoning_effort_sends_none(use_settings) -> None:
    use_settings(gemini_reasoning_effort="")
    gemini = respx.post(GEMINI_URL).mock(return_value=_ok())

    assert await _normalize() == INTENT

    assert "reasoning_effort" not in json.loads(gemini.calls[0].request.content)


@pytest.mark.asyncio
@respx.mock
async def test_bad_request_moves_on_without_resting(use_settings) -> None:
    use_settings()
    gemini = respx.post(GEMINI_URL).mock(return_value=httpx.Response(400))
    respx.post(GROQ_URL).mock(return_value=_ok())

    await _normalize()
    await _normalize()

    assert gemini.call_count == 2


@pytest.mark.asyncio
@respx.mock
async def test_timeouts_and_server_errors_fall_through_to_the_last_provider(
    use_settings,
) -> None:
    use_settings()
    respx.post(GEMINI_URL).mock(side_effect=httpx.ReadTimeout("slow"))
    respx.post(GROQ_URL).mock(return_value=httpx.Response(503))
    openrouter = respx.post(OPENROUTER_URL).mock(return_value=_ok())

    assert await _normalize() == INTENT
    assert openrouter.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_all_providers_failing_means_no_provider_answered(use_settings) -> None:
    use_settings()
    respx.post(GEMINI_URL).mock(return_value=httpx.Response(429))
    respx.post(GROQ_URL).mock(return_value=httpx.Response(403))
    respx.post(OPENROUTER_URL).mock(
        return_value=httpx.Response(200, json={"choices": []})
    )

    with pytest.raises(llm_providers.LlmUnavailableError):
        await _normalize()


@pytest.mark.asyncio
@respx.mock
async def test_when_all_providers_rest_the_first_to_recover_is_tried(
    use_settings,
) -> None:
    use_settings(llm_providers=[], llm_max_retries=0)
    gemini = respx.post(GEMINI_URL).mock(
        side_effect=[httpx.Response(429), _ok()],
    )

    with pytest.raises(llm_providers.LlmUnavailableError):
        await _normalize()
    assert await _normalize() == INTENT
    assert gemini.call_count == 2


@pytest.mark.asyncio
@respx.mock
async def test_invalid_output_does_not_rotate_providers(use_settings) -> None:
    use_settings()
    respx.post(GEMINI_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "normalize_intent",
                                        "arguments": "{}",
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )
    )
    groq = respx.post(GROQ_URL).mock(return_value=_ok())

    with pytest.raises(exceptions.IntentValidationError):
        await _normalize()
    assert not groq.called


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (httpx.Response(429, headers={"Retry-After": "12"}), 12.0),
        (httpx.Response(429), 60.0),
        (httpx.Response(401), llm_providers.AUTH_FAILURE_COOLDOWN_SECONDS),
        (httpx.Response(500), 60.0),
        (httpx.Response(400), None),
        (httpx.Response(404), None),
    ],
)
def test_cooldown_for_http_errors(response: httpx.Response, expected) -> None:
    request = httpx.Request("POST", GEMINI_URL)
    response.request = request
    error = httpx.HTTPStatusError("failed", request=request, response=response)

    assert llm_providers.cooldown_for(error, 60.0) == expected


@pytest.mark.asyncio
@respx.mock
async def test_rate_limit_then_success_retries_the_same_provider(
    use_settings, llm_backoff_sleeps: list[float]
) -> None:
    settings = use_settings()
    usage = llm_providers.start_request(settings)
    gemini = respx.post(GEMINI_URL).mock(side_effect=[httpx.Response(429), _ok()])
    groq = respx.post(GROQ_URL).mock(return_value=_ok())

    assert await _normalize() == INTENT

    assert gemini.call_count == 2
    assert not groq.called
    assert len(llm_backoff_sleeps) == 1
    assert usage.providers == ["gemini"]
    assert usage.retries == 1


@pytest.mark.asyncio
@respx.mock
async def test_unavailable_is_retried_like_a_rate_limit(use_settings) -> None:
    use_settings()
    gemini = respx.post(GEMINI_URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(503), _ok()]
    )

    assert await _normalize() == INTENT
    assert gemini.call_count == 3


@pytest.mark.asyncio
@respx.mock
async def test_second_provider_answers_after_the_first_runs_out_of_retries(
    use_settings,
) -> None:
    settings = use_settings(llm_max_retries=2)
    usage = llm_providers.start_request(settings)
    gemini = respx.post(GEMINI_URL).mock(return_value=httpx.Response(429))
    groq = respx.post(GROQ_URL).mock(return_value=_ok())

    assert await _normalize() == INTENT

    assert gemini.call_count == 3
    assert groq.call_count == 1
    assert usage.providers == ["groq"]


@pytest.mark.asyncio
@respx.mock
async def test_every_provider_down_raises_after_retrying_each(use_settings) -> None:
    use_settings(llm_max_retries=1)
    routes = [
        respx.post(url).mock(return_value=httpx.Response(503))
        for url in (GEMINI_URL, GROQ_URL, OPENROUTER_URL)
    ]

    with pytest.raises(llm_providers.LlmUnavailableError):
        await _normalize()
    assert [route.call_count for route in routes] == [2, 2, 2]


@pytest.mark.asyncio
@respx.mock
async def test_errors_other_than_429_and_503_are_not_retried(use_settings) -> None:
    use_settings()
    gemini = respx.post(GEMINI_URL).mock(return_value=httpx.Response(500))
    respx.post(GROQ_URL).mock(return_value=_ok())

    await _normalize()

    assert gemini.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_backoff_doubles_with_jitter_up_to_the_cap(
    use_settings, llm_backoff_sleeps: list[float]
) -> None:
    use_settings(
        llm_providers=[],
        llm_max_retries=4,
        llm_retry_base_seconds=1,
        llm_retry_max_delay_seconds=4,
        llm_retry_budget_seconds=60,
    )
    respx.post(GEMINI_URL).mock(return_value=httpx.Response(429))

    with pytest.raises(llm_providers.LlmUnavailableError):
        await _normalize()

    ceilings = [1, 2, 4, 4]
    assert len(llm_backoff_sleeps) == len(ceilings)
    for delay, ceiling in zip(llm_backoff_sleeps, ceilings, strict=True):
        assert ceiling / 2 <= delay <= ceiling


@pytest.mark.asyncio
@respx.mock
async def test_retry_after_is_honoured_when_it_fits(
    use_settings, llm_backoff_sleeps: list[float]
) -> None:
    use_settings()
    respx.post(GEMINI_URL).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "2"}), _ok()]
    )

    assert await _normalize() == INTENT
    assert llm_backoff_sleeps == [2.0]


@pytest.mark.asyncio
@respx.mock
async def test_retries_stop_when_the_request_budget_is_spent(
    use_settings, llm_backoff_sleeps: list[float]
) -> None:
    settings = use_settings(llm_retry_base_seconds=1, llm_retry_budget_seconds=0.1)
    llm_providers.start_request(settings)
    gemini = respx.post(GEMINI_URL).mock(return_value=httpx.Response(429))
    groq = respx.post(GROQ_URL).mock(return_value=_ok())

    assert await _normalize() == INTENT

    assert gemini.call_count == 1
    assert groq.call_count == 1
    assert llm_backoff_sleeps == []


@pytest.mark.asyncio
@respx.mock
async def test_the_slow_path_client_retries_too(use_settings) -> None:
    settings = use_settings(llm_providers=[])
    gemini = respx.post(GEMINI_URL).mock(
        side_effect=[httpx.Response(429), httpx.Response(200, json={"id": "x"})]
    )

    assert await llm_providers.complete_chat(settings, {"messages": []}) == {"id": "x"}
    assert gemini.call_count == 2
