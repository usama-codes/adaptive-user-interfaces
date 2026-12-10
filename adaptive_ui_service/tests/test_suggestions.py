# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import uuid
from types import SimpleNamespace

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from adaptive_ui_service.app.core import dependencies
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import SessionStore, get_session_store
from adaptive_ui_service.app.main import app
from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.services import diff_store_service, implicit_signals

OPENPROJECT_URL = "http://openproject.test"
STORED_VERSION_ID = uuid.UUID("5b0c1f7e-27f4-4c3e-9d8e-0a7f3c2b9e11")
HIDE_AUTHOR = {"action": "set_column_visibility", "target": "author", "value": False}


def _signal(column: str = "author", occurrences: int = 3, visits: int = 5) -> dict:
    return {
        "type": "column_hidden",
        "column": column,
        "occurrences": occurrences,
        "visits": visits,
    }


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
    ],
    ids=["change-in-signal", "change-in-body", "too-many", "selector", "unknown-type"],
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
