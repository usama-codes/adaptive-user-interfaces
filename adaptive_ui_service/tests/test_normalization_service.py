# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import json
from io import StringIO

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from loguru import logger

from adaptive_ui_service.app.core import exceptions
from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.services import llm_providers, normalization_service

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
USER_CONTEXT = {
    "capabilities": [{"id": "time_charts"}],
    "destinations": ["secondary_panel"],
}
INTENT = {
    "action": "move",
    "target_capability_id": "time_charts",
    "destination": "secondary_panel",
    "confidence": 0.95,
    "clarification_question": None,
}


def _tool_call_response(arguments: str | dict) -> httpx.Response:
    encoded_arguments = (
        arguments if isinstance(arguments, str) else json.dumps(arguments)
    )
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
                                    "arguments": encoded_arguments,
                                }
                            }
                        ]
                    }
                }
            ]
        },
    )


@pytest.fixture
def gemini_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        normalization_service.config,
        "get_settings",
        lambda: Settings(
            gemini_api_key="test-key",
            gemini_model="gemini-test",
            gemini_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            gemini_timeout=12,
            intent_validation_max_retries=2,
            llm_providers=[],
        ),
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("gemini_settings")
@respx.mock
async def test_normalize_intent_parses_tool_call() -> None:
    route = respx.post(GEMINI_URL).mock(return_value=_tool_call_response(INTENT))
    stream = StringIO()
    sink_id = logger.add(stream, serialize=True, level="INFO")

    try:
        result = await normalization_service.normalize_intent(
            "Move the time charts to a secondary location",
            USER_CONTEXT,
        )
    finally:
        logger.remove(sink_id)

    assert result == INTENT
    assert len(route.calls) == 1
    request = route.calls[0].request
    assert request.headers["Authorization"] == "Bearer test-key"
    request_body = json.loads(request.content)
    function = request_body["tools"][0]["function"]
    assert function["parameters"] == normalization_service.load_intent_schema()

    records = [json.loads(line)["record"] for line in stream.getvalue().splitlines()]
    success_log = next(
        record
        for record in records
        if record["message"] == "intent_validation_succeeded"
    )
    assert success_log["extra"]["retry_count"] == 0


@pytest.mark.asyncio
@pytest.mark.usefixtures("gemini_settings")
@respx.mock
async def test_normalize_intent_valid_on_second_try_feeds_validation_error() -> None:
    invalid_intent = {**INTENT, "confidence": 1.5}
    route = respx.post(GEMINI_URL).mock(
        side_effect=[
            _tool_call_response(invalid_intent),
            _tool_call_response(INTENT),
        ]
    )
    stream = StringIO()
    sink_id = logger.add(stream, serialize=True, level="INFO")

    try:
        result = await normalization_service.normalize_intent(
            "Move the time charts to a secondary location",
            USER_CONTEXT,
        )
    finally:
        logger.remove(sink_id)

    assert result == INTENT
    assert len(route.calls) == 2

    retry_request_body = json.loads(route.calls[1].request.content)
    retry_messages = retry_request_body["messages"]
    assert len(retry_messages) == 4
    assert retry_messages[-1]["role"] == "user"
    assert "confidence" in retry_messages[-1]["content"]
    assert "1.5" in retry_messages[-1]["content"]

    records = [json.loads(line)["record"] for line in stream.getvalue().splitlines()]
    retry_logs = [
        record for record in records if record["message"] == "intent_validation_retry"
    ]
    assert len(retry_logs) == 1
    assert retry_logs[0]["extra"]["retry_count"] == 1

    success_log = next(
        record
        for record in records
        if record["message"] == "intent_validation_succeeded"
    )
    assert success_log["extra"]["retry_count"] == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("gemini_settings")
@respx.mock
async def test_normalize_intent_fails_after_three_attempts() -> None:
    route = respx.post(GEMINI_URL).mock(
        side_effect=[
            _tool_call_response({**INTENT, "action": "delete"}),
            _tool_call_response({**INTENT, "unexpected_field": True}),
            _tool_call_response("{not-valid-json"),
            _tool_call_response(INTENT),
        ]
    )
    stream = StringIO()
    sink_id = logger.add(stream, serialize=True, level="INFO")

    try:
        with pytest.raises(exceptions.IntentValidationError):
            await normalization_service.normalize_intent(
                "Move the time charts to a secondary location",
                USER_CONTEXT,
            )
    finally:
        logger.remove(sink_id)

    assert len(route.calls) == 3

    second_messages = json.loads(route.calls[1].request.content)["messages"]
    assert "delete" in second_messages[-1]["content"]

    third_messages = json.loads(route.calls[2].request.content)["messages"]
    assert "unexpected_field" in third_messages[-1]["content"]

    records = [json.loads(line)["record"] for line in stream.getvalue().splitlines()]
    retry_logs = [
        record for record in records if record["message"] == "intent_validation_retry"
    ]
    assert [record["extra"]["retry_count"] for record in retry_logs] == [1, 2]

    failed_log = next(
        record for record in records if record["message"] == "intent_validation_failed"
    )
    assert failed_log["extra"]["retry_count"] == 2
    assert failed_log["extra"]["max_retries"] == 2


@pytest.mark.asyncio
@pytest.mark.usefixtures("gemini_settings")
@respx.mock
async def test_normalize_intent_low_confidence_returns_fallback() -> None:
    low_confidence_intent = {**INTENT, "confidence": 0.2}
    respx.post(GEMINI_URL).mock(return_value=_tool_call_response(low_confidence_intent))

    result = await normalization_service.normalize_intent(
        "Maybe move something",
        USER_CONTEXT,
    )

    assert result == {
        "action": "clarify",
        "target_capability_id": None,
        "destination": None,
        "confidence": 0.2,
        "clarification_question": "I couldn't understand that request. Try rephrasing.",
    }
    normalization_service.validate_intent_output(result)


@pytest.mark.asyncio
@pytest.mark.usefixtures("gemini_settings")
@pytest.mark.parametrize(
    ("model_output", "expected_action"),
    [
        (
            {
                "action": "clarify",
                "target_capability_id": None,
                "destination": None,
                "confidence": 0.1,
                "clarification_question": "What do you mean by asdf qwer?",
            },
            "clarify",
        ),
        (
            {
                "action": "unsupported",
                "target_capability_id": None,
                "destination": None,
                "confidence": 0.95,
                "clarification_question": None,
            },
            "unsupported",
        ),
        (
            {
                "action": "clarify",
                "target_capability_id": None,
                "destination": None,
                "confidence": 0.8,
                "clarification_question": None,
            },
            "clarify",
        ),
        (
            {
                "action": "move",
                "target_capability_id": None,
                "destination": None,
                "confidence": 0.85,
                "clarification_question": None,
            },
            "clarify",
        ),
    ],
)
@respx.mock
async def test_normalize_intent_gibberish_returns_fallback_message(
    model_output: dict,
    expected_action: str,
) -> None:
    respx.post(GEMINI_URL).mock(return_value=_tool_call_response(model_output))

    result = await normalization_service.normalize_intent("asdf qwer", USER_CONTEXT)

    assert result["action"] == expected_action
    assert result["target_capability_id"] is None
    assert result["destination"] is None
    assert (
        result["clarification_question"]
        == "I couldn't understand that request. Try rephrasing."
    )
    normalization_service.validate_intent_output(result)


@pytest.mark.usefixtures("gemini_settings")
@respx.mock
def test_validation_exhaustion_uses_global_error_handler_format() -> None:
    respx.post(GEMINI_URL).mock(
        return_value=_tool_call_response({**INTENT, "confidence": 2.0})
    )

    test_app = FastAPI()
    test_app.add_exception_handler(exceptions.APIError, exceptions.api_error_handler)

    @test_app.post("/normalize")
    async def normalize_endpoint() -> dict:
        return await normalization_service.normalize_intent("Move charts", USER_CONTEXT)

    with TestClient(test_app) as client:
        response = client.post("/normalize")

    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "INTENT_VALIDATION_ERROR",
            "message": "Intent output failed schema validation",
        }
    }


@pytest.mark.asyncio
@pytest.mark.usefixtures("gemini_settings")
@respx.mock
async def test_normalize_intent_missing_tool_call_means_no_provider_answered() -> None:
    respx.post(GEMINI_URL).mock(
        return_value=httpx.Response(
            200,
            json={"choices": [{"message": {"content": "not a tool call"}}]},
        )
    )

    with pytest.raises(llm_providers.LlmUnavailableError):
        await normalization_service.normalize_intent("Move the charts", USER_CONTEXT)


@pytest.mark.asyncio
@pytest.mark.usefixtures("gemini_settings")
@respx.mock
@pytest.mark.parametrize("written_null", ["null", "NULL", ""])
async def test_normalize_intent_reads_a_null_string_as_null(written_null: str) -> None:
    respx.post(GEMINI_URL).mock(
        return_value=_tool_call_response({**INTENT, "destination": written_null})
    )

    intent = await normalization_service.normalize_intent(
        "Move the charts", USER_CONTEXT
    )

    assert intent["destination"] is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("gemini_settings")
@respx.mock
async def test_normalize_intent_rejects_unknown_capability() -> None:
    unknown_intent = {**INTENT, "target_capability_id": "unknown"}
    respx.post(GEMINI_URL).mock(return_value=_tool_call_response(unknown_intent))

    with pytest.raises(exceptions.NormalizationError):
        await normalization_service.normalize_intent("Move the charts", USER_CONTEXT)
