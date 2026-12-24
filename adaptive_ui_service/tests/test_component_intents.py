# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Requests for new components: normalization and the generation corpus (T6.6)."""

import json

import httpx
import jsonschema
import pytest
import respx

from adaptive_ui_service.app.core import exceptions
from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.models.component_spec import (
    ACTIONS,
    BLOCKS,
    PAGES,
    SOURCES,
)
from adaptive_ui_service.app.prompts.intent_extraction import (
    FEW_SHOT_EXAMPLES,
    SYSTEM_PROMPT,
)
from adaptive_ui_service.app.services import normalization_service
from adaptive_ui_service.app.services.data_sources import spec_violation
from adaptive_ui_service.app.services.permissions_service import ProjectAccess
from scripts.benchmark_normalization import (
    classify,
    load_generation_cases,
    load_requests,
)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
USER_CONTEXT = {
    "capabilities": [{"id": "time_charts"}],
    "destinations": ["secondary_panel"],
}
CREATE = {
    "action": "create_component",
    "target_capability_id": None,
    "destination": None,
    "confidence": 0.9,
    "clarification_question": None,
}
CORPUS = load_generation_cases()


@pytest.fixture(autouse=True)
def gemini_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        normalization_service.config,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            gemini_api_key="test-key",
            gemini_model="gemini-test",
            gemini_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            llm_providers=[],
        ),
    )


def _model_returns(*intents: dict) -> respx.Route:
    return respx.post(GEMINI_URL).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "function": {
                                            "name": "normalize_intent",
                                            "arguments": json.dumps(intent),
                                        }
                                    }
                                ]
                            }
                        }
                    ]
                },
            )
            for intent in intents
        ]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("named", "current", "expected"),
    [
        ({"page": "my_page"}, "work_packages", "my_page"),
        ({"page": "current_page"}, "work_packages", "work_packages"),
        ({}, "work_packages", "work_packages"),
        ({"page": None}, "gantt", "gantt"),
        ({"page": "null"}, "gantt", "gantt"),
        ({"page": "meetings"}, None, "meetings"),
    ],
)
@respx.mock
async def test_the_page_is_the_named_one_or_else_the_current_one(
    named: dict, current: str | None, expected: str
) -> None:
    _model_returns({**CREATE, **named})

    intent = await normalization_service.normalize_intent(
        "Add a card with my overdue tasks to that page", USER_CONTEXT, current
    )

    assert intent == {**CREATE, "page": expected}
    normalization_service.validate_intent_output(intent)


@pytest.mark.parametrize("case", CORPUS["cases"], ids=lambda case: case["id"])
def test_a_corpus_request_that_names_a_page_mentions_a_place(case: dict) -> None:
    if case["page"] != case["current_page"]:
        assert normalization_service.names_a_place(case["text"])


@pytest.mark.asyncio
@respx.mock
async def test_a_page_inferred_from_the_data_is_ignored() -> None:
    _model_returns({**CREATE, "page": "meetings"})

    intent = await normalization_service.normalize_intent(
        "Make a card that lists the meetings I'm invited to", USER_CONTEXT, "my_page"
    )

    assert intent["page"] == "my_page"


@pytest.mark.asyncio
@respx.mock
async def test_without_any_page_the_intent_has_none() -> None:
    _model_returns({**CREATE, "page": "current_page"})

    intent = await normalization_service.normalize_intent("Add a card", USER_CONTEXT)

    assert intent == CREATE


@pytest.mark.asyncio
@respx.mock
async def test_a_component_intent_never_points_at_existing_ui() -> None:
    _model_returns(
        {
            **CREATE,
            "target_capability_id": "made_up",
            "destination": "my_page",
            "clarification_question": "Which one?",
        }
    )

    intent = await normalization_service.normalize_intent("Add a card", USER_CONTEXT)

    assert intent == CREATE


@pytest.mark.asyncio
@respx.mock
async def test_other_intents_keep_their_shape() -> None:
    move = {
        **CREATE,
        "action": "move",
        "target_capability_id": "time_charts",
        "destination": "secondary_panel",
    }
    _model_returns({**move, "page": "my_page"})

    intent = await normalization_service.normalize_intent(
        "Move the time charts", USER_CONTEXT, "work_packages"
    )

    assert intent == move


@pytest.mark.asyncio
@respx.mock
async def test_an_unknown_page_from_the_model_is_retried() -> None:
    route = _model_returns(
        {**CREATE, "page": "wiki"}, {**CREATE, "action": "unsupported"}
    )

    intent = await normalization_service.normalize_intent("Add a card", USER_CONTEXT)

    assert len(route.calls) == 2
    assert intent["action"] == "unsupported"


@pytest.mark.asyncio
@respx.mock
async def test_an_unsure_component_intent_asks_to_rephrase() -> None:
    _model_returns({**CREATE, "confidence": 0.1, "page": "my_page"})

    intent = await normalization_service.normalize_intent("Add", USER_CONTEXT)

    assert intent["action"] == "clarify"
    assert "page" not in intent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answered", "kept"),
    [
        ({"actions": ["change_status", "log_time"]}, ["change_status", "log_time"]),
        ({"actions": []}, None),
        ({"actions": None}, None),
        ({}, None),
    ],
)
@respx.mock
async def test_the_intent_lists_the_edits_asked_for(
    answered: dict, kept: list[str] | None
) -> None:
    _model_returns({**CREATE, **answered})

    intent = await normalization_service.normalize_intent(
        "Add a card where I can work on my tasks", USER_CONTEXT
    )

    assert intent.get("actions") == kept
    normalization_service.validate_intent_output(intent)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "edit"),
    [
        (
            "Build a board of the open bugs with a column for each status",
            "change_status",
        ),
        (
            "I need a list of the tasks assigned to me so I know what to log time on",
            "log_time",
        ),
    ],
)
@respx.mock
async def test_an_edit_the_request_does_not_mention_is_ignored(
    text: str, edit: str
) -> None:
    _model_returns({**CREATE, "actions": [edit]})

    intent = await normalization_service.normalize_intent(text, USER_CONTEXT)

    assert "actions" not in intent


@pytest.mark.parametrize("case", CORPUS["cases"], ids=lambda case: case["id"])
def test_a_corpus_request_with_edits_mentions_them(case: dict) -> None:
    if case.get("actions"):
        assert normalization_service.names_an_edit(case["text"])


@pytest.mark.asyncio
@respx.mock
async def test_an_unknown_edit_is_retried_and_other_intents_have_none() -> None:
    route = _model_returns(
        {**CREATE, "actions": ["delete"]},
        {**CREATE, "action": "unsupported", "actions": ["change_status"]},
    )

    intent = await normalization_service.normalize_intent("Add a card", USER_CONTEXT)

    assert len(route.calls) == 2
    assert intent["action"] == "unsupported"
    assert "actions" not in intent


@pytest.mark.asyncio
async def test_an_unknown_current_page_is_refused() -> None:
    with pytest.raises(exceptions.IntentValidationError):
        await normalization_service.normalize_intent("Add a card", USER_CONTEXT, "wiki")


def test_the_intent_schema_and_prompt_know_every_page() -> None:
    schema = normalization_service.load_intent_schema()

    assert schema["properties"]["page"]["enum"] == ["current_page", *PAGES]
    assert all(f"- {page}: " in SYSTEM_PROMPT for page in PAGES)


def test_the_intent_schema_and_prompt_know_every_action() -> None:
    schema = normalization_service.load_intent_schema()

    assert schema["properties"]["actions"]["items"]["enum"] == list(ACTIONS)
    assert all(name in SYSTEM_PROMPT for name in ACTIONS)


def test_every_prompt_example_is_a_valid_intent() -> None:
    for example in FEW_SHOT_EXAMPLES:
        try:
            normalization_service.validate_intent_output(example["intent"])
        except jsonschema.ValidationError as error:
            pytest.fail(f"{example['request']}: {error.message}")


def test_no_corpus_request_is_a_prompt_example() -> None:
    examples = {example["request"].lower() for example in FEW_SHOT_EXAMPLES}

    assert not examples & {request["text"].lower() for request in load_requests()}


def test_the_corpus_covers_every_page_block_source_and_both_outcomes() -> None:
    cases = CORPUS["cases"]

    assert len(cases) == 47
    assert {case["block"] for case in cases} == set(BLOCKS)
    assert {case["source"] for case in cases} == set(SOURCES)
    assert {(case["page"], case["refused"]) for case in cases} == {
        (page, refused) for page in PAGES for refused in (True, False)
    }
    edits = [case for case in cases if case.get("actions")]
    assert {name for case in edits for name in case["actions"]} == set(ACTIONS)


@pytest.mark.parametrize("case", CORPUS["cases"], ids=lambda case: case["id"])
@pytest.mark.parametrize("scope", ["current_project", "all_projects"])
def test_the_gate_agrees_with_each_refused_label(case: dict, scope: str) -> None:
    permissions = frozenset(CORPUS["permission_profiles"][case["permission_profile"]])
    access = ProjectAccess(
        user_id=5, project_id=1, permissions_by_project={1: permissions}
    )
    fields = case.get("fields") or [next(iter(SOURCES[case["source"]].fields))]
    spec = {
        "fields": [{"field": name} for name in fields],
        "source": {"name": case["source"], "scope": scope},
        "actions": [{"type": name} for name in case.get("actions", [])],
    }

    assert (spec_violation(spec, access) is not None) is case["refused"]


@pytest.mark.parametrize(
    ("group", "intent", "bucket"),
    [
        ("generation", {**CREATE, "page": "my_page"}, "correct"),
        ("generation", {**CREATE, "page": "gantt"}, "wrong_page"),
        ("generation", {**CREATE, "action": "show"}, "missed"),
        (
            "generation",
            {**CREATE, "page": "my_page", "actions": ["log_time"]},
            "wrong_actions",
        ),
        ("pipeline", {**CREATE, "action": "show"}, "correct"),
        ("change_requests", CREATE, "misrouted"),
        ("composite", None, "error"),
    ],
)
def test_the_benchmark_scores_each_outcome(
    group: str, intent: dict | None, bucket: str
) -> None:
    request = {"group": group, "expected_page": "my_page", "expected_actions": []}

    assert classify(request, intent) == bucket
