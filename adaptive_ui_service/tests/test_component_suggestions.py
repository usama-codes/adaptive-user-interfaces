# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Suggesting a component for a view the user keeps setting up (T7.2). The widget's
part, finding the view, is in widget/tests/adaptive-intent-widget.test.js."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
import respx
from pydantic import TypeAdapter, ValidationError

from adaptive_ui_service.app.services import component_suggestion_service as suggestion
from adaptive_ui_service.app.services import (
    implicit_signals,
    llm_providers,
    option_catalogue,
    suggestion_metrics,
)
from adaptive_ui_service.app.services.component_generation_service import (
    GENERATE_COMPONENT_TOOL,
)
from adaptive_ui_service.app.services.governance_service import validate_component_spec
from adaptive_ui_service.tests.test_component_generation import _access
from adaptive_ui_service.tests.test_intent import (  # noqa: F401
    _enable_slow_path,
    _mock_openproject_permissions,
    pipeline_client,
    stored_diffs,
)
from adaptive_ui_service.tests.test_slow_path_service import (  # noqa: F401
    _settings,
    _text,
    _turn,
    model,
)

ROOT = Path(__file__).parents[2]
CORPUS = json.loads(
    (ROOT / "docs" / "evaluation" / "suggestion_cases.json").read_text(encoding="utf-8")
)
CASES = {case["id"]: case for case in CORPUS["cases"]}
CATALOGUE = option_catalogue.load_snapshot()
WIDGET_JS = ROOT / "widget" / "adaptive-intent-widget.js"


def _signal(view: dict[str, Any], columns: str = "fields") -> dict[str, Any]:
    return {
        "type": "view_repeated",
        "occurrences": 3,
        "visits": 4,
        "filters": view["filters"],
        "sort": view["sort"],
        "group_by": view["group_by"],
        "columns_added": view[columns],
    }


MY_OVERDUE = _signal(CASES["S-01"]["expected"])


def _answer(**changes: Any) -> dict[str, Any]:
    """What the model returns; its data choices must not survive."""
    return {
        "title": "My overdue work",
        "page": "my_page",
        "block": "list",
        "source": "news",
        "scope": "all_projects",
        "filters": [{"field": "status", "operator": "c", "values": []}],
        "sort": [{"field": "id", "direction": "desc"}],
        "actions": ["change_status"],
        "fields": [{"field": "subject"}],
        **changes,
    }


async def _suggest(signal: dict[str, Any], *permissions: str):
    return await suggestion.suggest(
        implicit_signals.ViewRepeatedSignal.model_validate(signal),
        catalogue=CATALOGUE,
        access=_access(*permissions),
        settings=_settings(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", [c for c in CASES.values() if c["expected"]], ids=lambda case: case["id"]
)
async def test_a_case_gives_the_expected_spec(case: dict, model) -> None:  # noqa: F811
    expected = case["expected"]
    block = "board" if expected["group_by"] else "table"
    model(_turn((GENERATE_COMPONENT_TOOL, _answer(block=block))))

    outcome = await _suggest(_signal(expected))

    assert outcome.capability is not None
    spec = outcome.capability.ui_change["value"]
    assert validate_component_spec(spec).passed
    assert (spec["page"], spec["actions"]) == ("work_packages", [])
    assert spec["source"]["name"] == expected["source"]
    assert spec["source"]["scope"] == "current_project"
    assert spec["source"]["filters"] == expected["filters"]
    assert spec["source"]["sort"] == ([expected["sort"]] if expected["sort"] else [])
    assert spec.get("board", {}).get("column_field") == expected["group_by"]
    assert set(expected["fields"]) <= {item["field"] for item in spec["fields"]}


@pytest.mark.asyncio
async def test_a_table_always_says_which_work_packages(model) -> None:  # noqa: F811
    only_progress = _answer(block="table", fields=[{"field": "percentageDone"}])
    model(_turn((GENERATE_COMPONENT_TOOL, only_progress)))

    outcome = await _suggest(_signal(CASES["S-04"]["expected"]))

    assert outcome.capability is not None
    spec = outcome.capability.ui_change["value"]
    assert [item["field"] for item in spec["fields"]] == ["subject", "percentageDone"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "signal",
    [
        _signal(CASES["S-11"]["visits"][0], "columns_added"),
        {**MY_OVERDUE, "group_by": "subject"},
        {**MY_OVERDUE, "columns_added": ["customField999"]},
        {
            **MY_OVERDUE,
            "filters": [
                {"field": "status", "operator": "=", "values": ["424242"]},
                {"field": "assignee", "operator": "=", "values": ["me"]},
            ],
        },
    ],
    ids=["not permitted", "not groupable", "unknown column", "unknown value"],
)
async def test_a_view_that_fails_a_gate_is_dropped_before_the_model_is_asked(
    signal: dict, model  # noqa: F811
) -> None:
    scripted = model()

    outcome = await _suggest(signal)

    assert outcome is suggestion.DROPPED
    assert scripted.requests == []


@pytest.mark.asyncio
async def test_a_spec_that_fails_a_gate_is_dropped(model) -> None:  # noqa: F811
    hours = _answer(fields=[{"field": "subject"}, {"field": "spentTime"}])
    model(_turn((GENERATE_COMPONENT_TOOL, hours)))

    assert await _suggest(MY_OVERDUE) is suggestion.DROPPED


@pytest.mark.asyncio
async def test_a_block_that_cannot_show_the_view_goes_back(
    model,  # noqa: F811
) -> None:
    grouped = _signal(CASES["S-03"]["expected"])
    chart = _answer(block="chart", chart={"type": "pie", "group_by": "status"})
    scripted = model(
        _turn((GENERATE_COMPONENT_TOOL, _answer(block="table"))),
        _turn((GENERATE_COMPONENT_TOOL, chart)),
    )

    outcome = await _suggest(grouped)

    error = json.loads(scripted.requests[1]["messages"][-1]["content"])["error"]
    assert error == "block must be one of: board, chart."
    assert outcome.capability is not None
    assert outcome.capability.ui_change["value"]["chart"] == {
        "type": "pie",
        "group_by": "assignee",
        "measure": "count",
    }


def test_the_request_names_values_but_no_person() -> None:
    status = CATALOGUE.filters["status"].values[0]
    view = implicit_signals.ViewRepeatedSignal.model_validate(
        {
            **MY_OVERDUE,
            "filters": [
                {"field": "status", "operator": "=", "values": [status.id]},
                {"field": "assignee", "operator": "=", "values": ["me", "5"]},
            ],
        }
    )

    request = suggestion.request_for(view, CATALOGUE, _access())

    assert f"status = {status.name}" in request
    assert "assignee = me, a chosen person" in request


@pytest.mark.parametrize(
    "changes",
    [
        {"filters": MY_OVERDUE["filters"][:1]},
        {"occurrences": 2},
        {"occurrences": 5},
        {"title": "x"},
        {
            "filters": [
                {"field": "subject", "operator": "~", "values": ["two words"]},
                *MY_OVERDUE["filters"],
            ]
        },
    ],
    ids=["one part", "two days", "more than visits", "extra field", "free text"],
)
def test_other_signals_are_refused(changes: dict) -> None:
    with pytest.raises(ValidationError):
        implicit_signals.ViewRepeatedSignal.model_validate({**MY_OVERDUE, **changes})


def test_the_widget_and_the_service_count_the_same_days() -> None:
    days = re.search(r"VIEW_MIN_DAYS = (\d+)", WIDGET_JS.read_text(encoding="utf-8"))

    assert days is not None
    assert int(days[1]) == implicit_signals.MIN_VIEW_DAYS == CORPUS["min_days"]


def _post(client, session_id: str, path: str = "component", **extra):
    return client.post(
        f"/suggestions/{path}",
        json={"session_id": session_id, "signal": MY_OVERDUE, **extra},
    )


@respx.mock
def test_a_suggestion_is_proposed_once_a_session_and_not_stored(
    pipeline_client,  # noqa: F811
    stored_diffs: list[dict],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    model,  # noqa: F811
) -> None:
    client, store, _ = pipeline_client
    _enable_slow_path(monkeypatch)
    _mock_openproject_permissions(permissions=["view_work_packages"])
    scripted = model(_turn((GENERATE_COMPONENT_TOOL, _answer())))
    session = store.create_session(user_id=42, project_id=10)

    first = _post(client, session.session_id).json()
    second = _post(client, session.session_id).json()

    assert (first["status"], first["version_id"]) == ("proposed", None)
    proposal = session.proposals[first["proposal_id"]]
    assert proposal.request_text == "My overdue work"
    assert proposal.spec == first["ui_change"]["value"]
    assert (second["status"], second["proposal_id"]) == ("fallback", None)
    assert len(scripted.requests) == 1
    assert stored_diffs == []


@respx.mock
def test_a_busy_model_does_not_use_up_the_suggestion(
    pipeline_client,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    model,  # noqa: F811
) -> None:
    client, store, _ = pipeline_client
    _enable_slow_path(monkeypatch)
    _mock_openproject_permissions(permissions=["view_work_packages"])
    model(
        llm_providers.LlmUnavailableError("busy"),
        _turn((GENERATE_COMPONENT_TOOL, _answer())),
    )
    session_id = store.create_session(user_id=42, project_id=10).session_id

    assert _post(client, session_id).json()["status"] == "fallback"
    assert _post(client, session_id).json()["status"] == "proposed"


def test_a_view_can_only_become_a_component(
    pipeline_client,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, store, _ = pipeline_client
    recorded: list[dict] = []

    async def record(db, **event) -> None:
        recorded.append(event)

    monkeypatch.setattr(suggestion_metrics, "record_event", record)
    session_id = store.create_session(user_id=42, project_id=10).session_id

    assert _post(client, session_id, "accept").status_code == 422
    assert _post(client, session_id, "events", outcome="shown").status_code == 204
    assert recorded == [
        {"signal_type": "view_repeated", "capability_id": None, "outcome": "shown"}
    ]
    assert TypeAdapter(implicit_signals.OfferedSignal).validate_python(MY_OVERDUE)
