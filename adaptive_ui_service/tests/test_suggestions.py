# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import re
import uuid
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from adaptive_ui_service.app.core import dependencies
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import SessionStore, get_session_store
from adaptive_ui_service.app.main import app
from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.services import (
    diff_store_service,
    implicit_signals,
    option_catalogue,
    suggestion_metrics,
)

OPENPROJECT_URL = "http://openproject.test"
STORED_VERSION_ID = uuid.UUID("5b0c1f7e-27f4-4c3e-9d8e-0a7f3c2b9e11")
HIDE_AUTHOR = {"action": "set_column_visibility", "target": "author", "value": False}
MY_TASKS = {
    "action": "set_query",
    "target": "work_packages",
    "value": {
        "filters": [{"field": "assigneeOrGroup", "operator": "=", "values": ["me"]}]
    },
}
WIDGET_JS = Path(__file__).parents[2] / "widget" / "adaptive-intent-widget.js"


def _signal(column: str = "author", occurrences: int = 3, visits: int = 5) -> dict:
    return {
        "type": "column_hidden",
        "column": column,
        "occurrences": occurrences,
        "visits": visits,
    }


def _query_signal(type_: str, occurrences: int = 3, visits: int = 5, **fields) -> dict:
    return {"type": type_, "occurrences": occurrences, "visits": visits, **fields}


def _assigned_to_me(**counts) -> dict:
    return _query_signal(
        "filter_applied", field="assigneeOrGroup", operator="=", values=["me"], **counts
    )


def _mock_permissions(permissions: list[str], project_id: int = 10) -> respx.Route:
    respx.get(f"{OPENPROJECT_URL}/api/v3/roles/3").mock(
        return_value=httpx.Response(200, json={"id": 3, "permissions": permissions})
    )
    return respx.get(f"{OPENPROJECT_URL}/api/v3/memberships").mock(
        return_value=httpx.Response(
            200,
            json={
                "_embedded": {
                    "elements": [
                        {
                            "_links": {
                                "project": {"href": f"/api/v3/projects/{project_id}"}
                            },
                            "_embedded": {"roles": [{"id": 3}]},
                        }
                    ]
                }
            },
        )
    )


@pytest.fixture
def stored_diffs(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    stored: list[dict] = []

    async def fake_write_diff(db, *, user_id: int, project_id: int, payload: dict):
        stored.append(
            {"user_id": user_id, "project_id": project_id, "payload": payload}
        )
        return SimpleNamespace(version_id=STORED_VERSION_ID, parent_id=None)

    monkeypatch.setattr(diff_store_service, "write_diff", fake_write_diff)
    return stored


@pytest.fixture
def client(stored_diffs: list[dict]):
    store = SessionStore()
    op_client = OpenProjectClient(
        base_url=OPENPROJECT_URL, api_token="test-op-token", max_retries=0
    )
    capabilities = load_manifest()

    async def no_database():
        yield None

    app.dependency_overrides[get_session_store] = lambda: store
    app.dependency_overrides[dependencies.get_openproject_client] = lambda: op_client
    app.dependency_overrides[dependencies.get_capabilities] = lambda: capabilities
    app.dependency_overrides[dependencies.get_db_session] = no_database
    try:
        with TestClient(app) as test_client:
            yield test_client, store
    finally:
        app.dependency_overrides.clear()


@respx.mock
def test_accepted_suggestion_is_governed_and_stored(client, stored_diffs) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)
    _mock_permissions(["view_work_packages"])

    response = test_client.post(
        "/suggestions/accept",
        json={"session_id": session.session_id, "signal": _signal()},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["intent"] == {
        "action": "hide",
        "target_capability_id": "column_hide_author",
        "destination": None,
        "confidence": 0.6,
        "clarification_question": None,
    }
    assert body["ui_change"] == HIDE_AUTHOR
    assert body["version_id"] == str(STORED_VERSION_ID)
    assert stored_diffs == [{"user_id": 42, "project_id": 10, "payload": HIDE_AUTHOR}]


@respx.mock
def test_openproject_column_ids_map_to_manifest_targets(client, stored_diffs) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)
    _mock_permissions(["view_work_packages"])

    response = test_client.post(
        "/suggestions/accept",
        json={"session_id": session.session_id, "signal": _signal("assignee")},
    )

    assert response.json()["capability"]["capability_id"] == "column_hide_assignee"
    assert stored_diffs[0]["payload"]["target"] == "assignedTo"


@respx.mock
def test_a_user_without_permission_is_rejected_and_nothing_stored(
    client, stored_diffs
) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)
    _mock_permissions([])

    response = test_client.post(
        "/suggestions/accept",
        json={"session_id": session.session_id, "signal": _signal()},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert response.json()["ui_change"] is None
    assert stored_diffs == []


@respx.mock
def test_a_column_without_a_capability_stores_nothing(client, stored_diffs) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)
    memberships = _mock_permissions(["view_work_packages"])

    response = test_client.post(
        "/suggestions/accept",
        json={"session_id": session.session_id, "signal": _signal("customField9")},
    )

    assert response.json()["status"] == "fallback"
    assert response.json()["intent"]["action"] == "unsupported"
    assert stored_diffs == []
    assert not memberships.called


@pytest.mark.parametrize(
    "body",
    [
        {"signal": {**_signal(), "ui_change": {"action": "delete_project"}}},
        {"signal": _signal(), "ui_change": HIDE_AUTHOR},
        {"signal": _signal(occurrences=6, visits=5)},
        {"signal": _signal(column="#main-menu")},
        {"signal": {**_signal(), "type": "dwell_time"}},
        {"signal": {**_assigned_to_me(), "operator": "LIKE"}},
        {"signal": {**_assigned_to_me(), "values": ["<script>"]}},
        {"signal": {**_assigned_to_me(), "values": ["1", "2", "3", "4", "5", "6"]}},
        {"signal": {**_assigned_to_me(), "ui_change": MY_TASKS}},
        {"signal": _query_signal("sort_applied", field="dueDate", direction="up")},
        {"signal": _query_signal("group_applied", group_by="#main-menu")},
        {
            "signal": _query_signal(
                "column_shown", column="author", occurrences=4, visits=3
            )
        },
    ],
    ids=[
        "change-in-signal",
        "change-in-body",
        "too-many",
        "selector",
        "unknown-type",
        "filter-operator",
        "filter-value",
        "filter-value-count",
        "change-in-filter",
        "sort-direction",
        "group-selector",
        "shown-too-many",
    ],
)
def test_only_a_well_formed_signal_is_accepted(client, stored_diffs, body) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)

    response = test_client.post(
        "/suggestions/accept", json={"session_id": session.session_id, **body}
    )

    assert response.status_code == 422
    assert stored_diffs == []


def test_a_project_is_required(client, stored_diffs) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=None)

    response = test_client.post(
        "/suggestions/accept",
        json={"session_id": session.session_id, "signal": _signal()},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "PROJECT_REQUIRED"
    assert stored_diffs == []


def test_an_unknown_session_is_refused(client, stored_diffs) -> None:
    test_client, _store = client

    response = test_client.post(
        "/suggestions/accept", json={"session_id": "missing", "signal": _signal()}
    )

    assert response.status_code == 401
    assert stored_diffs == []


def test_every_manifest_column_hide_is_reachable_from_a_signal() -> None:
    capabilities = load_manifest()
    hides = [
        capability
        for capability in capabilities
        if capability.ui_change.get("action") == "set_column_visibility"
        and capability.ui_change.get("value") is False
    ]
    widget_ids = {"assignedTo": "assignee"}

    for capability in hides:
        column = widget_ids.get(
            capability.ui_change["target"], capability.ui_change["target"]
        )
        signal = implicit_signals.ColumnHiddenSignal(
            type="column_hidden", column=column, occurrences=3, visits=3
        )
        assert implicit_signals.capability_for(signal, capabilities) == capability


@respx.mock
def test_a_filter_suggestion_is_governed_and_stored_as_set_query(
    client, stored_diffs
) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)
    _mock_permissions(["view_work_packages"])

    response = test_client.post(
        "/suggestions/accept",
        json={"session_id": session.session_id, "signal": _assigned_to_me()},
    )

    body = response.json()
    assert body["status"] == "ok"
    assert body["intent"]["target_capability_id"] == "query_filter_assigned_to_me"
    assert body["intent"]["confidence"] == 0.6
    assert body["ui_change"] == MY_TASKS
    assert stored_diffs == [{"user_id": 42, "project_id": 10, "payload": MY_TASKS}]


@respx.mock
def test_a_query_suggestion_without_permission_is_rejected(
    client, stored_diffs
) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)
    _mock_permissions([])

    response = test_client.post(
        "/suggestions/accept",
        json={
            "session_id": session.session_id,
            "signal": _query_signal("group_applied", group_by="status"),
        },
    )

    assert response.json()["status"] == "rejected"
    assert stored_diffs == []


@respx.mock
def test_a_filter_without_a_capability_stores_nothing(client, stored_diffs) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)
    memberships = _mock_permissions(["view_work_packages"])

    response = test_client.post(
        "/suggestions/accept",
        json={
            "session_id": session.session_id,
            "signal": _query_signal(
                "filter_applied", field="type", operator="=", values=["1"]
            ),
        },
    )

    assert response.json()["status"] == "fallback"
    assert stored_diffs == []
    assert not memberships.called


@pytest.mark.parametrize(
    ("signal", "capability_id"),
    [
        (
            _query_signal("column_shown", column="storyPoints"),
            "column_toggle_story_points",
        ),
        (_query_signal("column_shown", column="assignee"), "column_toggle_assignee"),
        (_query_signal("column_shown", column="author"), "column_show_author"),
        (_assigned_to_me(), "query_filter_assigned_to_me"),
        (
            _query_signal("filter_applied", field="status", operator="o", values=[]),
            "query_filter_open",
        ),
        (
            _query_signal("sort_applied", field="dueDate", direction="asc"),
            "query_sort_due_date",
        ),
        (_query_signal("group_applied", group_by="status"), "query_group_status"),
        (_query_signal("group_applied", group_by=None), "query_ungroup"),
    ],
    ids=lambda value: value if isinstance(value, str) else value["type"],
)
def test_each_signal_type_maps_to_its_capability(signal, capability_id) -> None:
    model = TypeAdapter(implicit_signals.Signal).validate_python(signal)

    capability = implicit_signals.capability_for(model, load_manifest())

    assert capability is not None
    assert capability.capability_id == capability_id


def test_a_signal_never_matches_the_opposite_column_change() -> None:
    capabilities = load_manifest()
    shown = implicit_signals.ColumnShownSignal(
        type="column_shown", column="author", occurrences=3, visits=3
    )
    hidden = implicit_signals.ColumnHiddenSignal(
        type="column_hidden", column="author", occurrences=3, visits=3
    )

    assert (
        implicit_signals.capability_for(shown, capabilities).ui_change["value"] is True
    )
    assert (
        implicit_signals.capability_for(hidden, capabilities).ui_change["value"]
        is False
    )


def test_every_manifest_column_show_is_reachable_from_a_signal() -> None:
    capabilities = load_manifest()
    shows = [
        capability
        for capability in capabilities
        if capability.ui_change.get("action") == "set_column_visibility"
        and capability.ui_change.get("value") is True
    ]
    widget_ids = {"assignedTo": "assignee"}

    for capability in shows:
        column = widget_ids.get(
            capability.ui_change["target"], capability.ui_change["target"]
        )
        signal = implicit_signals.ColumnShownSignal(
            type="column_shown", column=column, occurrences=3, visits=3
        )
        assert implicit_signals.capability_for(signal, capabilities) == capability


def _widget_query_signals() -> list[dict]:
    """The signals behind the widget's QUERY_SIGNAL_LABELS, as signalFromKey
    builds them."""
    block = re.search(
        r"const QUERY_SIGNAL_LABELS = \{(.*?)\n  \};", WIDGET_JS.read_text(), re.DOTALL
    )
    assert block is not None
    signals = []
    for key in re.findall(r'^\s*"([^"]+)":', block.group(1), re.MULTILINE):
        kind, *parts = key.split(":")
        if kind == "filter":
            values = parts[2].split(",") if parts[2] else []
            signals.append(
                _query_signal(
                    "filter_applied", field=parts[0], operator=parts[1], values=values
                )
            )
        elif kind == "sort":
            signals.append(
                _query_signal("sort_applied", field=parts[0], direction=parts[1])
            )
        else:
            signals.append(_query_signal("group_applied", group_by=parts[0] or None))
    return signals


def _signal_expressible(capability) -> bool:
    # Generated capabilities name values ("In progress"), while the widget
    # records the ids it sees, so they are not suggested from signals yet.
    if capability.ui_change.get("action") != "set_query" or (
        capability.capability_id.startswith(option_catalogue.GENERATED_PREFIXES)
    ):
        return False
    value = capability.ui_change["value"]
    return (set(value) == {"filters"} and len(value["filters"]) == 1) or set(value) in (
        {"sort_by"},
        {"group_by"},
    )


def test_the_widget_suggests_exactly_the_query_changes_a_capability_applies() -> None:
    capabilities = load_manifest()
    adapter = TypeAdapter(implicit_signals.Signal)

    reached = [
        implicit_signals.capability_for(adapter.validate_python(signal), capabilities)
        for signal in _widget_query_signals()
    ]

    assert None not in reached
    assert len({capability.capability_id for capability in reached}) == len(reached)
    assert {capability.capability_id for capability in reached} == {
        capability.capability_id
        for capability in capabilities
        if _signal_expressible(capability)
    }


@pytest.fixture
def recorded_events(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Replace the count store; the real one is covered by
    test_suggestion_metrics.py."""
    recorded: list[dict] = []

    async def fake_record_event(db, **fields) -> None:
        recorded.append(fields)

    monkeypatch.setattr(suggestion_metrics, "record_event", fake_record_event)
    return recorded


@pytest.mark.parametrize("outcome", ["shown", "accepted", "not_now", "stopped"])
def test_each_suggestion_outcome_is_counted(
    client, recorded_events, outcome: str
) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)

    response = test_client.post(
        "/suggestions/events",
        json={
            "session_id": session.session_id,
            "signal": _signal(),
            "outcome": outcome,
        },
    )

    assert response.status_code == 204
    assert recorded_events == [
        {
            "signal_type": "column_hidden",
            "capability_id": "column_hide_author",
            "outcome": outcome,
        }
    ]


def test_only_signal_type_capability_and_outcome_are_kept(
    client, recorded_events
) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)

    test_client.post(
        "/suggestions/events",
        json={
            "session_id": session.session_id,
            "signal": _assigned_to_me(),
            "outcome": "accepted",
        },
    )

    assert recorded_events == [
        {
            "signal_type": "filter_applied",
            "capability_id": "query_filter_assigned_to_me",
            "outcome": "accepted",
        }
    ]
    kept = str(recorded_events)
    for detail in ("assigneeOrGroup", "me", "42", "10", session.session_id):
        assert f"'{detail}'" not in kept


def test_a_signal_without_a_capability_is_counted_without_one(
    client, recorded_events
) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)

    test_client.post(
        "/suggestions/events",
        json={
            "session_id": session.session_id,
            "signal": _signal("customField9"),
            "outcome": "shown",
        },
    )

    assert recorded_events == [
        {"signal_type": "column_hidden", "capability_id": None, "outcome": "shown"}
    ]


@pytest.mark.parametrize(
    "body",
    [
        {"signal": _signal(), "outcome": "clicked"},
        {"signal": _signal()},
        {"signal": _signal(), "outcome": "shown", "url": "/projects/demo"},
        {"signal": {**_signal(), "work_package_id": 7}, "outcome": "shown"},
        {"signal": _signal(column="#main-menu"), "outcome": "shown"},
    ],
    ids=["unknown-outcome", "no-outcome", "url", "work-package", "selector"],
)
def test_only_a_well_formed_event_is_counted(client, recorded_events, body) -> None:
    test_client, store = client
    session = store.create_session(user_id=42, project_id=10)

    response = test_client.post(
        "/suggestions/events", json={"session_id": session.session_id, **body}
    )

    assert response.status_code == 422
    assert recorded_events == []


def test_an_event_needs_a_session(client, recorded_events) -> None:
    test_client, _store = client

    response = test_client.post(
        "/suggestions/events",
        json={"session_id": "missing", "signal": _signal(), "outcome": "shown"},
    )

    assert response.status_code == 401
    assert recorded_events == []
