# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import httpx
import jsonschema
from jsonschema import Draft202012Validator
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from adaptive_ui_service.app.core import config, exceptions
from adaptive_ui_service.app.models.component_spec import PAGES
from adaptive_ui_service.app.prompts.intent_extraction import SYSTEM_PROMPT
from adaptive_ui_service.app.services import llm_providers

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "intent.json"
TOOL_NAME = "normalize_intent"
FALLBACK_MESSAGE = "I couldn't understand that request. Try rephrasing."
BUSY_MESSAGE = "The assistant is busy right now. Try again in a moment."
EXECUTABLE_ACTIONS = frozenset({"move", "hide", "show", "reorder"})
CREATE_COMPONENT = "create_component"
# What the model answers when the request names no page.
CURRENT_PAGE = "current_page"
# The model tends to infer a page from the data ("the meetings I'm invited to"), so
# its page counts only when the request also mentions a place.
_NAMES_A_PLACE = re.compile(
    r"\b(pages?|overview|dashboard|home|homepage|screen)\b"
    r"|\b(on|onto|to|in|under|below|beneath|above|beside|next to)"
    r" ((the|my|our|this) )?(project )?"
    r"(boards?|gantt|calendar|meetings?|time tracking|work packages?)\b",
    re.IGNORECASE,
)

# Likewise, it reads "a column for each status" as wanting to change the status.
_NAMES_AN_EDIT = re.compile(
    r"\b(i|we) (can|could|should|want to|need to)\b"
    r"|\b(lets?|allows?|allowing) (me|us)\b"
    r"|\b(able|a way|option|buttons?|form) (to|for)\b"
    r"|\b(edit(able|ing)?|chang(e|ing|eable)|updat(e|ing)|drag(ging)?)\b"
    r"|\b(resched\w+|adjust(ing)?|assign(ing)?|logging|commenting)\b"
    r"|\b(add|write|leave) (a )?comments?\b",
    re.IGNORECASE,
)


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "move",
        "hide",
        "show",
        "reorder",
        "compose",
        "create_component",
        "unsupported",
        "clarify",
    ]
    target_capability_id: str | None
    destination: str | None
    confidence: float = Field(ge=0, le=1)
    clarification_question: str | None
    page: str | None = None
    actions: list[str] | None = None


@lru_cache(maxsize=1)
def _read_intent_schema() -> str:
    return SCHEMA_PATH.read_text(encoding="utf-8")


def load_intent_schema() -> dict:
    try:
        return json.loads(_read_intent_schema())
    except (OSError, json.JSONDecodeError) as error:
        raise exceptions.NormalizationError() from error


@lru_cache(maxsize=1)
def _intent_validator() -> Draft202012Validator:
    return Draft202012Validator(load_intent_schema())


def validate_intent_output(data: object, schema: dict | None = None) -> dict:
    validator = _intent_validator() if schema is None else Draft202012Validator(schema)
    validator.validate(data)
    return data


def _reject_invalid_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


NULLABLE_FIELDS = ("target_capability_id", "destination", "clarification_question")


def _is_blank(value: object) -> bool:
    return value is None or (
        isinstance(value, str) and value.strip().lower() in ("", "null")
    )


def _parse_and_validate_arguments(
    arguments: str,
    validator: Draft202012Validator,
) -> dict:
    parsed = json.loads(arguments, parse_constant=_reject_invalid_json_constant)
    if isinstance(parsed, dict):
        # Models sometimes write a null field as the string "null".
        for field in NULLABLE_FIELDS:
            value = parsed.get(field)
            if field in parsed and _is_blank(value):
                parsed[field] = None
        if "page" in parsed and _is_blank(parsed["page"]):
            del parsed["page"]
        if "actions" in parsed and _is_blank(parsed["actions"]):
            del parsed["actions"]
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
        logger.bind(target_capability_id=target_capability_id).warning(
            "intent_unknown_capability"
        )
        raise exceptions.NormalizationError()

    if destination is not None and destination not in destinations:
        logger.bind(destination=destination).warning("intent_unknown_destination")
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


def _fallback_intent(
    intent: dict,
    event: str,
    action: Literal["clarify", "unsupported"] = "clarify",
    **log_fields: object,
) -> dict:
    confidence = float(intent["confidence"])
    logger.bind(confidence=confidence, **log_fields, action=intent["action"]).info(
        event
    )
    fallback = {
        "action": action,
        "target_capability_id": None,
        "destination": None,
        "confidence": confidence,
        "clarification_question": FALLBACK_MESSAGE,
    }
    _intent_validator().validate(fallback)
    return fallback


def busy_intent() -> dict:
    """The intent returned when no language-model provider answered."""
    return {
        "action": "unsupported",
        "target_capability_id": None,
        "destination": None,
        "confidence": 0.0,
        "clarification_question": None,
    }


def _has_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def names_a_place(text: str) -> bool:
    return _NAMES_A_PLACE.search(text) is not None


def names_an_edit(text: str) -> bool:
    return _NAMES_AN_EDIT.search(text) is not None


def _resolve_intent(
    intent: dict,
    raw_text: str,
    capability_ids: set[str],
    destinations: set[str],
    confidence_threshold: float,
    current_page: str | None,
) -> dict:
    action = intent["action"]
    named_page = intent.pop("page", None)
    edits = intent.pop("actions", None)

    if float(intent["confidence"]) < confidence_threshold:
        return _fallback_intent(
            intent,
            "intent_low_confidence_fallback",
            threshold=confidence_threshold,
        )

    if action == "unsupported":
        return _fallback_intent(
            intent, "intent_unresolvable_fallback", action="unsupported"
        )

    if action == CREATE_COMPONENT:
        component_intent = {
            **intent,
            **({"actions": edits} if edits and names_an_edit(raw_text) else {}),
            "target_capability_id": None,
            "destination": None,
            "clarification_question": None,
        }
        named = named_page not in (None, CURRENT_PAGE) and names_a_place(raw_text)
        page = named_page if named else current_page
        return {**component_intent, "page": page} if page else component_intent

    if action == "clarify" and not _has_text(intent.get("clarification_question")):
        return _fallback_intent(intent, "intent_unresolvable_fallback")

    if action in EXECUTABLE_ACTIONS and not _has_text(
        intent.get("target_capability_id")
    ):
        return _fallback_intent(intent, "intent_unresolvable_fallback")

    _validate_context_references(intent, capability_ids, destinations)
    return intent


async def normalize_intent(
    raw_text: str, user_context: dict, current_page: str | None = None
) -> dict:
    """The canonical intent of a request.

    A `create_component` intent has the `page` the component is for: the one the
    request names, or else `current_page`. Without either it has no `page`. `actions`
    lists the edits the user wants to make in it, and is left out when there are none.
    """
    if not raw_text.strip():
        raise exceptions.IntentValidationError("raw_text must not be empty")
    if not isinstance(user_context, dict):
        raise exceptions.IntentValidationError("user_context must be an object")
    if current_page is not None and current_page not in PAGES:
        raise exceptions.IntentValidationError("current_page is not a known page")

    capability_ids = _context_values(user_context, "capabilities")
    destinations = _context_values(user_context, "destinations")

    settings = config.get_settings()
    providers = llm_providers.configured_providers(settings)
    if not providers:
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
    validator = _intent_validator()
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

    last_error: Exception | None = None
    for provider_key, provider in llm_providers.provider_pool.ordered(providers):
        try:
            intent = await _normalize_with_provider(
                provider,
                user_content=user_content,
                tools=tools,
                validator=validator,
                settings=settings,
            )
        except (httpx.HTTPError, ValueError, exceptions.NormalizationError) as error:
            last_error = error
            cooldown = llm_providers.cooldown_for(error, settings.llm_cooldown_seconds)
            if cooldown is not None:
                llm_providers.provider_pool.rest(provider_key, cooldown)
            llm_providers.log_provider_failure(provider, error, cooldown)
            continue

        return _resolve_intent(
            intent=intent,
            raw_text=raw_text,
            capability_ids=capability_ids,
            destinations=destinations,
            confidence_threshold=settings.intent_confidence_threshold,
            current_page=current_page,
        )

    raise llm_providers.LlmUnavailableError(
        "No language-model provider answered"
    ) from last_error


async def _normalize_with_provider(
    provider: llm_providers.LlmProvider,
    *,
    user_content: str,
    tools: list[dict],
    validator: Draft202012Validator,
    settings: config.Settings,
) -> dict:
    """Ask one provider for a schema-valid intent.

    Transport, HTTP and payload errors are raised for the caller to try the next
    provider. Output that still fails validation after the retries raises
    IntentValidationError, which ends normalization.
    """
    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]
    tool_choice = {
        "type": "function",
        "function": {"name": TOOL_NAME},
    }
    timeout = (
        provider.timeout if provider.timeout is not None else settings.gemini_timeout
    )
    max_retries = settings.intent_validation_max_retries

    async with httpx.AsyncClient(timeout=timeout) as client:
        for retry_count in range(max_retries + 1):
            request_body = {
                "model": provider.model,
                "messages": messages,
                "tools": tools,
                "tool_choice": tool_choice,
            }
            response = await llm_providers.post_chat(
                client, provider, request_body, settings
            )
            payload = response.json()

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
                        provider=provider.name,
                        retry_count=retry_count + 1,
                        max_retries=max_retries,
                        error=error_detail,
                    ).warning("intent_validation_retry")
                    messages.extend(_build_retry_messages(arguments, error_detail))
                    continue

                logger.bind(
                    provider=provider.name,
                    retry_count=retry_count,
                    max_retries=max_retries,
                    error=error_detail,
                ).error("intent_validation_failed")
                raise exceptions.IntentValidationError(
                    "Intent output failed schema validation"
                ) from error

            logger.bind(provider=provider.name, retry_count=retry_count).info(
                "intent_validation_succeeded"
            )
            return intent

    raise exceptions.IntentValidationError("Intent output failed schema validation")
