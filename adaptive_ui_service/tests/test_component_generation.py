# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Generating component specs from a request (T6.2)."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from adaptive_ui_service.app.models.component_spec import ACTIONS, SOURCES
from adaptive_ui_service.app.services import component_generation_service as generation
from adaptive_ui_service.app.services import option_catalogue, router
from adaptive_ui_service.app.services.component_options import (
    resolve_spec,
    source_options,
)
from adaptive_ui_service.app.services.governance_service import validate_component_spec
from adaptive_ui_service.app.services.permissions_service import (
    PermissionSet,
    ProjectAccess,
)
from adaptive_ui_service.tests.test_intent import (  # noqa: F401
    GEMINI_URL,
    _enable_slow_path,
    _gemini_tool_response,
    _mock_openproject_permissions,
    _tool_calls_response,
    pipeline_client,
    stored_diffs,
)
from adaptive_ui_service.tests.test_slow_path_service import (  # noqa: F401
    _settings,
    _text,
    _turn,
    model,
)
from scripts.benchmark_fast_path import DEFAULT_CASES
from scripts.benchmark_generation import classify
from scripts.benchmark_normalization import GENERATION_CASES, load_generation_cases
from scripts.benchmark_pipeline import COMPOSITE_CASES

EXAMPLES = Path(__file__).parents[1] / "schemas" / "component_examples"
CATALOGUE = option_catalogue.load_snapshot()
CORPUS = load_generation_cases()
EDIT_CORPUS = load_generation_cases(
    GENERATION_CASES.with_name("edit_generation_cases.json")
)
TODAY = date(2026, 12, 23)
OVERDUE_CARD: dict[str, Any] = {
    "title": "My overdue work packages",
    "page": "my_page",
    "slot": "page_top",
    "block": "card",
    "card": {"mode": "list", "field": None},
    "source": "work_packages",
    "scope": "all_projects",
    "filters": [
        {"field": "assignee", "operator": "=", "values": ["me"]},
        {"field": "status", "operator": "o", "values": []},
        {"field": "dueDate", "operator": "<t-", "values": ["1"]},
    ],
    "limit": 10,
    "fields": [{"field": "subject", "label": None}, {"field": "dueDate"}],
}
CREATE_INTENT = {
    "action": "create_component",
    "target_capability_id": None,
    "destination": None,
    "confidence": 0.95,
    "clarification_question": None,
    "page": "my_page",
}
REQUEST = "Show my overdue work packages as a card on My Page"


def _access(*permissions: str, project_id: int | None = 10) -> ProjectAccess:
    return ProjectAccess(
        user_id=42,
        project_id=project_id,
        permissions_by_project={10: frozenset(permissions or ["view_work_packages"])},
        project_names={10: "Demo Project"},
    )


async def _generate(
    page: str | None = "my_page",
    access: ProjectAccess | None = None,
    requested_actions: tuple[str, ...] = (),
    **settings: Any,
) -> generation.GenerationOutcome:
    return await generation.generate(
        REQUEST,
        page=page,
        current_page="work_packages",
        catalogue=CATALOGUE,
        access=access or _access(),
        settings=_settings(**settings),
        today=TODAY,
        requested_actions=requested_actions,
    )


def _build(access: ProjectAccess | None = None, **changes: Any) -> dict[str, Any]:
    arguments = {**OVERDUE_CARD, **changes}
    return generation.build_spec(arguments, None, CATALOGUE, access or _access())


def _source(name: str, *filters: tuple[str, str, list[str]]) -> dict[str, Any]:
    return {
        "source": name,
        "scope": "current_project",
        "filters": [
            {"field": field, "operator": operator, "values": values}
            for field, operator, values in filters
        ],
    }


@pytest.mark.asyncio
async def test_a_request_becomes_a_valid_spec(model) -> None:  # noqa: F811
    scripted = model(_turn((generation.GENERATE_COMPONENT_TOOL, OVERDUE_CARD)))

    outcome = await _generate()

    assert outcome.status == "generated"
    assert outcome.capability is not None
    change = outcome.capability.ui_change
    assert (change["action"], change["target"]) == (
        "add_component",
        "my-overdue-work-packages",
    )
    spec = change["value"]
    assert validate_component_spec(spec).passed
    assert spec["card"] == {"mode": "list"}
    assert spec["actions"] == []
    context = json.loads(scripted.requests[0]["messages"][1]["content"])
    assert context["today"] == "2026-12-23 (Wednesday)"
    assert context["default_scope"] == "all_projects"
    assert context["slots"] == {"my_page": ["page_top", "page_bottom"]}


@pytest.mark.asyncio
async def test_the_prompt_offers_only_what_the_user_may_read(
    model,  # noqa: F811
) -> None:
    scripted = model(_text("No."))

    await _generate(page="project_overview")

    context = json.loads(scripted.requests[0]["messages"][1]["content"])
    assert set(context["sources"]) == {"work_packages", "versions", "current_user"}
    work_packages = context["sources"]["work_packages"]
    assert "spentTime" not in work_packages["fields"] + work_packages["sum"]
    assert work_packages["filters"]["watcher"]["values"] == "only 'me'"
    assert "time_entries" in context["not_permitted"]["sources"]
    assert "spentTime" in context["not_permitted"]["fields"]["work_packages"]


@pytest.mark.asyncio
async def test_an_invalid_spec_is_sent_back_with_the_reason(
    model,  # noqa: F811
) -> None:
    invalid = {**OVERDUE_CARD, "fields": [{"field": "deadline"}]}
    scripted = model(
        _turn((generation.GENERATE_COMPONENT_TOOL, invalid)),
        _turn((generation.GENERATE_COMPONENT_TOOL, OVERDUE_CARD)),
    )

    outcome = await _generate()

    assert outcome.status == "generated"
    assert (
        "fields.0"
        in json.loads(scripted.requests[1]["messages"][-1]["content"])["error"]
    )


@pytest.mark.asyncio
async def test_a_value_that_does_not_exist_is_named_in_the_reply(
    model,  # noqa: F811
) -> None:
    unknown = {
        **OVERDUE_CARD,
        **_source("work_packages", ("status", "=", ["Doing"])),
    }
    model(_turn((generation.GENERATE_COMPONENT_TOOL, unknown)), _text("No."))

    outcome = await _generate()

    assert outcome.status == "failed"
    assert 'There is no status called "Doing" here.' in outcome.message


@pytest.mark.asyncio
async def test_retries_are_limited(model) -> None:  # noqa: F811
    invalid = _turn((generation.GENERATE_COMPONENT_TOOL, {"title": "x"}))
    scripted = model(invalid, invalid)

    outcome = await _generate(slow_path_max_retries=1)

    assert outcome.status == "failed"
    assert outcome.message == generation.GENERATION_FAILED_MESSAGE
    assert len(scripted.requests) == 2


@pytest.mark.asyncio
async def test_a_spec_the_user_may_not_read_is_refused_at_once(
    model,  # noqa: F811
) -> None:
    hours = {
        **OVERDUE_CARD,
        **_source("time_entries"),
        "fields": [{"field": "hours"}],
    }
    scripted = model(_turn((generation.GENERATE_COMPONENT_TOOL, hours)))

    outcome = await _generate()

    assert (outcome.status, outcome.capability) == ("rejected", None)
    assert '"View time entries"' in outcome.message
    assert len(scripted.requests) == 1


@pytest.mark.asyncio
async def test_the_missing_permission_is_looked_up_not_taken_from_the_model(
    model,  # noqa: F811
) -> None:
    refusal = {
        "reason": "not_permitted",
        "source": "work_packages",
        "fields": ["spentTime"],
    }
    model(_turn((generation.CANNOT_BUILD_TOOL, refusal)))

    outcome = await _generate(page="work_packages")

    assert outcome.status == "rejected"
    assert '"View time entries"' in outcome.message


@pytest.mark.asyncio
async def test_a_wrong_claim_of_no_permission_is_corrected(
    model,  # noqa: F811
) -> None:
    refusal = {"reason": "not_permitted", "source": "work_packages", "fields": []}
    model(
        _turn((generation.CANNOT_BUILD_TOOL, refusal)),
        _turn((generation.GENERATE_COMPONENT_TOOL, OVERDUE_CARD)),
    )

    assert (await _generate()).status == "generated"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reason", "status", "message"),
    [
        ("no_data", "failed", generation.NO_DATA_MESSAGE),
        ("not_a_component", "not_a_component", ""),
    ],
)
async def test_other_refusals(
    model, reason: str, status: str, message: str  # noqa: F811
) -> None:
    refusal = _turn((generation.CANNOT_BUILD_TOOL, {"reason": reason}))
    model(refusal, refusal)

    outcome = await _generate()

    assert (outcome.status, outcome.message) == (status, message)


@pytest.mark.asyncio
async def test_no_data_is_checked_once_more(model) -> None:  # noqa: F811
    scripted = model(
        _turn((generation.CANNOT_BUILD_TOOL, {"reason": "no_data"})),
        _turn((generation.GENERATE_COMPONENT_TOOL, OVERDUE_CARD)),
    )

    outcome = await _generate()

    assert outcome.status == "generated"
    assert "once more" in scripted.requests[1]["messages"][-1]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("actions", [(), ("change_status",)])
async def test_the_model_is_told_the_edits_normalization_found(
    model, actions: tuple[str, ...]  # noqa: F811
) -> None:
    scripted = model(_turn((generation.GENERATE_COMPONENT_TOOL, OVERDUE_CARD)))

    await _generate(requested_actions=actions)

    sent = json.loads(scripted.requests[0]["messages"][1]["content"])
    assert sent.get("requested_actions", []) == list(actions)


def test_the_requested_page_wins_and_the_slot_fits_it() -> None:
    spec = generation.build_spec(
        {**OVERDUE_CARD, "page": "work_package", "slot": "details_panel"},
        "my_page",
        CATALOGUE,
        _access(),
    )

    assert (spec["page"], spec["slot"]) == ("my_page", "page_top")


@pytest.mark.parametrize(
    "block",
    [
        {
            "block": "chart",
            "chart": {"type": "bar", "group_by": "status", "measure": "count"},
        },
        {"block": "board", "board": {"column_field": "status"}},
        {"block": "card", "card": {"mode": "sum", "field": "estimatedTime"}},
    ],
)
def test_totals_read_as_many_rows_as_allowed(block: dict) -> None:
    assert _build(**block, limit=5)["source"]["limit"] == 50


def test_a_card_shows_no_more_rows_than_fit() -> None:
    assert _build(limit=20)["source"]["limit"] == 10


def test_no_filter_means_every_work_package_not_only_open_ones() -> None:
    assert _build(filters=[])["source"]["filters"] == [
        {"field": "status", "operator": "*", "values": []}
    ]


def test_names_become_ids() -> None:
    spec = _build(
        page="boards",
        **_source(
            "work_packages", ("type", "=", ["Bug"]), ("project", "=", ["Demo Project"])
        ),
    )

    assert [item["values"] for item in spec["source"]["filters"]] == [["7"], ["10"]]


def test_a_project_the_user_is_not_in_is_refused_without_saying_it_exists() -> None:
    with pytest.raises(generation.PermissionViolation) as refused:
        _build(**_source("work_packages", ("project", "=", ["Secret"])))

    assert "Secret" not in str(refused.value)


def test_a_custom_field_must_exist_here() -> None:
    with pytest.raises(option_catalogue.OptionError):
        _build(fields=[{"field": "customField999"}])


@pytest.mark.parametrize("title", ["2026 goals", "Überfällig", "x" * 80, "---"])
def test_every_title_gives_a_valid_id(title: str) -> None:
    assert validate_component_spec(_build(title=title)).passed


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.json")), ids=lambda p: p.stem)
def test_every_example_passes_the_option_gate(path: Path) -> None:
    spec = json.loads(path.read_text(encoding="utf-8"))

    resolved = resolve_spec(spec, CATALOGUE, _access())

    assert validate_component_spec(resolved).passed


@pytest.mark.parametrize("name", SOURCES)
def test_every_filter_a_spec_may_name_has_options(name: str) -> None:
    options = source_options(name, CATALOGUE, _access())

    assert set(SOURCES[name].filters) <= set(options.filters)


def test_upcoming_is_only_for_the_meeting_time() -> None:
    access = _access("view_work_packages", "view_meetings")
    meetings = _build(
        access,
        page="meetings",
        card={"mode": "count"},
        **_source("meetings", ("time", "upcoming", [])),
        fields=[{"field": "title"}],
    )
    assert meetings["source"]["filters"][0]["operator"] == "upcoming"

    with pytest.raises(option_catalogue.OptionError):
        _build(**_source("work_packages", ("dueDate", "upcoming", [])))


def test_only_requests_for_a_new_element_skip_the_shortcuts() -> None:
    skipped = [
        case["id"]
        for case in CORPUS["cases"]
        if not router.asks_for_component(case["text"])
    ]
    # Neither names several changes nor matches a capability directly.
    assert skipped == ["N-21", "N-22"]

    existing = list(CORPUS["change_requests"])
    for path in (DEFAULT_CASES, COMPOSITE_CASES):
        existing += json.loads(path.read_text(encoding="utf-8"))["cases"]
    # C-045 does ask for something new, but no source has sprint data.
    assert [c["id"] for c in existing if router.asks_for_component(c["text"])] == [
        "C-045"
    ]


def test_governance_checks_a_generated_spec_again() -> None:
    capability = generation.component_capability(_build())
    outcome = generation.GenerationOutcome(status="generated", capability=capability)

    decision = router.route_component(
        CREATE_INTENT,
        outcome,
        PermissionSet(user_id=42, project_id=10, permissions=[]),
        _access("view_news"),
    )

    assert (decision.status, decision.capability) == ("rejected", None)


def _ask(client, store, text: str = REQUEST) -> dict:
    session = store.create_session(user_id=42, project_id=10)
    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": text,
            "page": "work_packages",
        },
    )
    assert response.status_code == 200
    return response.json()


@respx.mock
def test_the_pipeline_proposes_a_component_and_stores_nothing(
    pipeline_client,  # noqa: F811
    stored_diffs: list[dict],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, store, _retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    _mock_openproject_permissions(permissions=["view_work_packages"])
    respx.post(GEMINI_URL).mock(
        side_effect=[
            _gemini_tool_response(CREATE_INTENT),
            _tool_calls_response((generation.GENERATE_COMPONENT_TOOL, OVERDUE_CARD)),
        ]
    )

    body = _ask(client, store)

    assert body["status"] == "proposed"
    assert body["version_id"] is None
    assert body["intent"] == CREATE_INTENT
    assert validate_component_spec(body["ui_change"]["value"]).passed
    assert body["message"] == (
        'I can add "My overdue work packages", a card for My Page.'
    )
    assert stored_diffs == []


@respx.mock
def test_the_pipeline_never_returns_a_refused_spec(
    pipeline_client,  # noqa: F811
    stored_diffs: list[dict],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, store, _retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    _mock_openproject_permissions(permissions=["view_news"])
    respx.post(GEMINI_URL).mock(
        side_effect=[
            _gemini_tool_response(CREATE_INTENT),
            _tool_calls_response((generation.GENERATE_COMPONENT_TOOL, OVERDUE_CARD)),
        ]
    )

    body = _ask(client, store)

    assert body["status"] == "rejected"
    assert (body["capability"], body["ui_change"]) == (None, None)
    assert '"View work packages"' in body["message"]
    assert stored_diffs == []


@respx.mock
@pytest.mark.parametrize("action", ["compose", "unsupported"])
def test_a_request_worded_as_a_component_is_generated_whatever_the_model_called_it(
    action: str, pipeline_client, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    client, store, _retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    _mock_openproject_permissions(permissions=["view_work_packages"])
    misread = {**CREATE_INTENT, "action": action}
    del misread["page"]
    respx.post(GEMINI_URL).mock(
        side_effect=[
            _gemini_tool_response(misread),
            _tool_calls_response((generation.GENERATE_COMPONENT_TOOL, OVERDUE_CARD)),
        ]
    )

    body = _ask(client, store, "I want a card of my open, overdue tasks and their type")

    assert body["status"] == "proposed"
    assert body["intent"]["action"] == "create_component"


@respx.mock
def test_generation_says_when_the_assistant_is_busy(
    pipeline_client, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    client, store, _retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    _mock_openproject_permissions(permissions=["view_work_packages"])
    respx.post(GEMINI_URL).mock(
        side_effect=[_gemini_tool_response(CREATE_INTENT), httpx.Response(400)]
    )

    body = _ask(client, store)

    assert body["status"] == "fallback"
    assert "busy" in body["message"]


# -- editable components (T7.1) ------------------------------------------------


def _editor() -> ProjectAccess:
    return _access("view_work_packages", "edit_work_packages")


def test_a_component_with_edits_is_version_2_and_shows_what_they_change() -> None:
    spec = _build(
        _editor(),
        block="table",
        fields=[{"field": "subject"}],
        actions=["change_status", "change_status"],
    )

    assert spec["spec_version"] == 2
    assert spec["actions"] == [{"type": "change_status"}]
    assert [item["field"] for item in spec["fields"]] == ["subject", "status"]


@pytest.mark.parametrize("actions", [None, []])
def test_a_component_without_edits_stays_version_1(actions: list | None) -> None:
    spec = _build(_editor(), actions=actions)

    assert (spec["spec_version"], spec["actions"]) == (1, [])


@pytest.mark.parametrize(
    "changes",
    [
        {"actions": ["delete"]},
        {"actions": "change_status"},
        {"actions": [["change_status"]]},
        {"actions": ["change_status"]},  # on a card
    ],
)
def test_an_action_that_does_not_fit_goes_back_to_the_model(changes: dict) -> None:
    with pytest.raises(generation.ProposalError):
        _build(_editor(), **changes)


def test_an_action_the_user_may_not_do_is_refused() -> None:
    with pytest.raises(generation.PermissionViolation, match="Edit work packages"):
        _build(block="table", actions=["change_assignee"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("permissions", "offered"),
    [
        ((), set()),
        (("change_work_package_status",), {"change_status"}),
        (("log_own_time",), {"log_time"}),
    ],
)
async def test_the_prompt_offers_only_the_edits_the_user_may_make(
    model, permissions: tuple[str, ...], offered: set[str]  # noqa: F811
) -> None:
    scripted = model(_text("No."))

    await _generate(
        page="work_packages", access=_access("view_work_packages", *permissions)
    )

    context = json.loads(scripted.requests[0]["messages"][1]["content"])
    assert set(context["actions"]) == offered
    assert set(context["not_permitted"]["actions"]) == set(ACTIONS) - offered


@pytest.mark.asyncio
async def test_a_refused_edit_names_the_permission(model) -> None:  # noqa: F811
    refusal = {
        "reason": "not_permitted",
        "source": "work_packages",
        "actions": ["add_comment"],
    }
    model(_turn((generation.CANNOT_BUILD_TOOL, refusal)))

    outcome = await _generate(page="work_packages")

    assert outcome.status == "rejected"
    assert '"Add work package comments"' in outcome.message


def _reply(status: str, spec: dict | None = None) -> dict:
    return {"status": status, "ui_change": {"value": spec} if spec else None}


def test_benchmark_scoring() -> None:
    cases = {case["id"]: case for case in CORPUS["cases"]}
    asked, refused = cases["N-21"], cases["N-03"]
    spec = {**_build(), "page": "my_page"}
    spent = {
        **spec,
        "chart": {"group_by": "type", "measure_field": "spentTime"},
        "block": "chart",
    }

    assert classify(asked, _reply("proposed", spec)) == "correct"
    assert classify(asked, _reply("proposed", {**spec, "page": "gantt"})) == (
        "wrong_page"
    )
    assert classify(asked, _reply("rejected")) == "wrongly_refused"
    assert classify(asked, _reply("fallback")) == "missed"
    assert classify(asked, None) == "error"
    assert classify(refused, _reply("rejected")) == "correct"
    assert classify(refused, _reply("fallback")) == "not_named"
    assert classify(refused, _reply("proposed", spent)) == "permission_violation"
    assert classify(refused, _reply("proposed", spec)) == "substituted"


def test_benchmark_scores_the_edits_offered() -> None:
    cases = {case["id"]: case for case in EDIT_CORPUS["cases"]}
    spec = _build(
        _editor(), page="work_packages", block="table", actions=["change_status"]
    )
    without = {**spec, "actions": []}

    assert classify(cases["A-01"], _reply("proposed", spec)) == "correct"
    assert classify(cases["A-01"], _reply("proposed", without)) == "wrong_actions"
    assert classify(cases["A-10"], _reply("proposed", spec)) == "permission_violation"
    assert classify(cases["A-10"], _reply("proposed", without)) == "substituted"


# -- changing a proposal (T6.9) -----------------------------------------------


def _revise(client, session_id: str, revises: str, text: str):
    return client.post(
        "/intent",
        json={
            "session_id": session_id,
            "raw_text": text,
            "page": "work_packages",
            "revises": revises,
        },
    )


@respx.mock
def test_a_change_to_a_proposal_is_generated_from_its_spec(
    pipeline_client,  # noqa: F811
    stored_diffs: list[dict],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, store, _retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    _mock_openproject_permissions(permissions=["view_work_packages"])
    as_list = {**OVERDUE_CARD, "block": "list"}
    as_list.pop("card", None)
    llm = respx.post(GEMINI_URL).mock(
        side_effect=[
            _gemini_tool_response(CREATE_INTENT),
            _tool_calls_response((generation.GENERATE_COMPONENT_TOOL, OVERDUE_CARD)),
            _tool_calls_response((generation.GENERATE_COMPONENT_TOOL, as_list)),
        ]
    )
    session = store.create_session(user_id=42, project_id=10)
    first = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": REQUEST,
            "page": "work_packages",
        },
    ).json()
    assert first["status"] == "proposed"

    response = _revise(client, session.session_id, first["proposal_id"], "as a list")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "proposed"
    assert body["version_id"] is None
    assert body["ui_change"]["value"]["block"] == "list"
    assert body["proposal_id"] not in (None, first["proposal_id"])
    assert llm.call_count == 3, "a change needs no normalization"
    context = json.loads(
        json.loads(llm.calls[2].request.content)["messages"][1]["content"]
    )
    assert context["request"] == "as a list"
    assert context["current_spec"] == first["ui_change"]["value"]
    assert context["page"] == first["ui_change"]["value"]["page"]
    kept = store.get_session(session.session_id).proposals[body["proposal_id"]]
    assert kept.request_text == REQUEST
    assert stored_diffs == []


@respx.mock
def test_a_change_the_model_cannot_make_says_so_and_stores_nothing(
    pipeline_client,  # noqa: F811
    stored_diffs: list[dict],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, store, _retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    _mock_openproject_permissions(permissions=["view_work_packages"])
    llm = respx.post(GEMINI_URL).mock(
        side_effect=[
            _gemini_tool_response(CREATE_INTENT),
            _tool_calls_response((generation.GENERATE_COMPONENT_TOOL, OVERDUE_CARD)),
            _tool_calls_response(
                (generation.CANNOT_BUILD_TOOL, {"reason": "not_a_component"})
            ),
        ]
    )
    session = store.create_session(user_id=42, project_id=10)
    first = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": REQUEST,
            "page": "work_packages",
        },
    ).json()

    body = _revise(
        client, session.session_id, first["proposal_id"], "hide the assignee"
    ).json()

    assert body["status"] == "fallback"
    assert body["message"].startswith("I couldn't change the component that way.")
    assert body["proposal_id"] is None
    assert llm.call_count == 3, "no slow path after a change"
    assert stored_diffs == []


def test_changing_an_unknown_proposal_is_not_found(
    pipeline_client,  # noqa: F811
    stored_diffs: list[dict],  # noqa: F811
) -> None:
    client, store, _retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)

    response = _revise(client, session.session_id, "no-such-proposal", "as a list")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PROPOSAL_NOT_FOUND"
    assert stored_diffs == []
