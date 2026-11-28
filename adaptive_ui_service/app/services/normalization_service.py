import json
from pathlib import Path
from typing import Literal

import httpx
import jsonschema
from jsonschema import Draft202012Validator
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from adaptive_ui_service.app.core import config, exceptions
from adaptive_ui_service.app.prompts.intent_extraction import SYSTEM_PROMPT

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "intent.json"
TOOL_NAME = "normalize_intent"
FALLBACK_MESSAGE = "I couldn't understand that request. Try rephrasing."
EXECUTABLE_ACTIONS = frozenset({"move", "hide", "show", "reorder"})


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["move", "hide", "show", "reorder", "unsupported", "clarify"]
    target_capability_id: str | None
    destination: str | None
    confidence: float = Field(ge=0, le=1)
    clarification_question: str | None


def load_intent_schema() -> dict:
    try:
        with SCHEMA_PATH.open(encoding="utf-8") as schema_file:
            return json.load(schema_file)
    except (OSError, json.JSONDecodeError) as error:
        raise exceptions.NormalizationError() from error


def validate_intent_output(data: object, schema: dict | None = None) -> dict:
    intent_schema = load_intent_schema() if schema is None else schema
    Draft202012Validator(intent_schema).validate(data)
    return data


def _reject_invalid_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def _parse_and_validate_arguments(
    arguments: str,
    validator: Draft202012Validator,
) -> dict:
    parsed = json.loads(arguments, parse_constant=_reject_invalid_json_constant)
    validator.validate(parsed)
    return parsed


def _format_validation_error(error: Exception) -> str:
    if isinstance(error, jsonschema.ValidationError):
        if error.absolute_path:
            path = ".".join(str(part) for part in error.absolute_path)
            return f"{path}: {error.message}"
        return error.message
    return str(error)


def _context_values(user_context: dict, key: str) -> set[str]:
    values = user_context.get(key, [])
    if not isinstance(values, list):
        raise exceptions.IntentValidationError(f"user_context.{key} must be a list")

    result: set[str] = set()
    for value in values:
        item = value.get("id") if isinstance(value, dict) else value
        if isinstance(item, str):
            result.add(item)
    return result


def _validate_context_references(
    intent: dict,
    capability_ids: set[str],
    destinations: set[str],
) -> None:
    target_capability_id = intent.get("target_capability_id")
    destination = intent.get("destination")

    if target_capability_id is not None and target_capability_id not in capability_ids:
        raise exceptions.NormalizationError()

    if destination is not None and destination not in destinations:
        raise exceptions.NormalizationError()


def _extract_tool_arguments(payload: object) -> str:
    if not isinstance(payload, dict):
        raise exceptions.NormalizationError()
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise exceptions.NormalizationError()

    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise exceptions.NormalizationError()
    tool_calls = message.get("tool_calls")
    if not isinstance(tool_calls, list):
        raise exceptions.NormalizationError()

    tool_call = next(
        (
            call
            for call in tool_calls
            if isinstance(call, dict)
            and isinstance(call.get("function"), dict)
            and call["function"].get("name") == TOOL_NAME
        ),
        None,
    )
    if tool_call is None:
        raise exceptions.NormalizationError()

    arguments = tool_call["function"].get("arguments")
    if not isinstance(arguments, str):
        raise exceptions.NormalizationError()
    return arguments


def _build_retry_messages(arguments: str, error_detail: str) -> list[dict[str, str]]:
    return [
        {"role": "assistant", "content": arguments},
        {
            "role": "user",
            "content": (
                f"The previous {TOOL_NAME} output failed JSON schema validation: "
                f"{error_detail}. Fix the validation error and call {TOOL_NAME} "
                "with a valid Intent JSON object."
            ),
        },
    ]


def _build_fallback_intent(
    confidence: float,
    action: Literal["clarify", "unsupported"] = "clarify",
) -> dict:
    return {
        "action": action,
        "target_capability_id": None,
        "destination": None,
        "confidence": float(confidence),
        "clarification_question": FALLBACK_MESSAGE,
    }


def _resolve_intent(
    intent: dict,
    capability_ids: set[str],
    destinations: set[str],
    confidence_threshold: float,
    validator: Draft202012Validator,
) -> dict:
    confidence = float(intent["confidence"])
    action = intent["action"]

    if confidence < confidence_threshold:
        logger.bind(
            confidence=confidence,
            threshold=confidence_threshold,
            action=action,
        ).info("intent_low_confidence_fallback")
        fallback = _build_fallback_intent(confidence=confidence, action="clarify")
        validator.validate(fallback)
        return fallback

    if action == "unsupported":
        logger.bind(confidence=confidence, action=action).info(
            "intent_unresolvable_fallback"
        )
        fallback = _build_fallback_intent(confidence=confidence, action="unsupported")
        validator.validate(fallback)
        return fallback

    if action == "clarify":
        question = intent.get("clarification_question")
        if not isinstance(question, str) or not question.strip():
            logger.bind(confidence=confidence, action=action).info(
                "intent_unresolvable_fallback"
            )
            fallback = _build_fallback_intent(confidence=confidence, action="clarify")
            validator.validate(fallback)
            return fallback
        _validate_context_references(intent, capability_ids, destinations)
        return intent

    if action in EXECUTABLE_ACTIONS:
        target_capability_id = intent.get("target_capability_id")
        if (
            not isinstance(target_capability_id, str)
            or not target_capability_id.strip()
        ):
            logger.bind(confidence=confidence, action=action).info(
                "intent_unresolvable_fallback"
            )
            fallback = _build_fallback_intent(confidence=confidence, action="clarify")
            validator.validate(fallback)
            return fallback

    _validate_context_references(intent, capability_ids, destinations)
    return intent


async def normalize_intent(raw_text: str, user_context: dict) -> dict:
    if not raw_text.strip():
        raise exceptions.IntentValidationError("raw_text must not be empty")
    if not isinstance(user_context, dict):
        raise exceptions.IntentValidationError("user_context must be an object")

    capability_ids = _context_values(user_context, "capabilities")
    destinations = _context_values(user_context, "destinations")

    settings = config.get_settings()
    if not settings.gemini_api_key:
        raise exceptions.NormalizationError()

    try:
        user_content = json.dumps(
            {"raw_text": raw_text, "user_context": user_context},
            ensure_ascii=False,
        )
    except (TypeError, ValueError) as error:
        raise exceptions.IntentValidationError(
            "user_context must be JSON serializable"
        ) from error

    intent_schema = load_intent_schema()
    validator = Draft202012Validator(intent_schema)
    max_retries = settings.intent_validation_max_retries

    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]
    tools = [
        {
            "type": "function",
            "function": {
                "name": TOOL_NAME,
                "description": "Return the user's request as a canonical Intent.",
                "parameters": intent_schema,
            },
        }
    ]
    tool_choice = {
        "type": "function",
        "function": {"name": TOOL_NAME},
    }
    endpoint = f"{settings.gemini_base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {settings.gemini_api_key}"}

    async with httpx.AsyncClient(timeout=settings.gemini_timeout) as client:
        for retry_count in range(max_retries + 1):
            request_body = {
                "model": settings.gemini_model,
                "messages": messages,
                "tools": tools,
                "tool_choice": tool_choice,
            }
            try:
                response = await client.post(
                    endpoint,
                    headers=headers,
                    json=request_body,
                )
                response.raise_for_status()
                payload = response.json()
            except (httpx.HTTPError, ValueError) as error:
                raise exceptions.NormalizationError() from error

            arguments = _extract_tool_arguments(payload)
            try:
                intent = _parse_and_validate_arguments(arguments, validator)
            except (
                json.JSONDecodeError,
                ValueError,
                jsonschema.ValidationError,
            ) as error:
                error_detail = _format_validation_error(error)
                if retry_count < max_retries:
                    logger.bind(
                        retry_count=retry_count + 1,
                        max_retries=max_retries,
                        error=error_detail,
                    ).warning("intent_validation_retry")
                    messages.extend(_build_retry_messages(arguments, error_detail))
                    continue

                logger.bind(
                    retry_count=retry_count,
                    max_retries=max_retries,
                    error=error_detail,
                ).error("intent_validation_failed")
                raise exceptions.IntentValidationError(
                    "Intent output failed schema validation"
                ) from error

            logger.bind(retry_count=retry_count).info("intent_validation_succeeded")
            return _resolve_intent(
                intent=intent,
                capability_ids=capability_ids,
                destinations=destinations,
                confidence_threshold=settings.intent_confidence_threshold,
                validator=validator,
            )

    raise exceptions.IntentValidationError("Intent output failed schema validation")
