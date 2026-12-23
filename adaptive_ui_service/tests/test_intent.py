# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import json
import time
import uuid
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from loguru import logger

from adaptive_ui_service.app.core import dependencies, user_assertion
from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import SessionStore, get_session_store
from adaptive_ui_service.app.main import app
from adaptive_ui_service.app.models.capability import Capability, load_manifest
from adaptive_ui_service.app.models.retrieval import ScoredCapability
from adaptive_ui_service.app.services import (
    diff_store_service,
    normalization_service,
    option_catalogue,
    permissions_service,
)
from adaptive_ui_service.app.services import router as router_service
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.app.services.widget_support import WIDGET_ACTIONS, applies

OPENPROJECT_URL = "http://openproject.test"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
STORED_VERSION_ID = uuid.UUID("0d3c7a2e-6a51-4b7e-9a39-2f0b6f3f1c55")


class StubRetriever:
    def __init__(self, results: list[ScoredCapability]) -> None:
        self._results = results

    def retrieve(self, query: str, k: int = 5) -> list[ScoredCapability]:
        return list(self._results[:k])


def _gemini_tool_response(intent: dict) -> httpx.Response:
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
                                    "arguments": json.dumps(intent),
                                }
                            }
                        ]
                    }
                }
            ]
        },
    )


def _mock_openproject_permissions(
    *,
    project_id: int = 10,
    role_id: int = 3,
    permissions: list[str],
) -> None:
    respx.get(f"{OPENPROJECT_URL}/api/v3/memberships").mock(
        return_value=httpx.Response(
            200,
            json={
                "_embedded": {
                    "elements": [
                        {
                            "_links": {
                                "project": {
                                    "href": f"/api/v3/projects/{project_id}",
                                    "title": "Demo Project",
                                }
                            },
                            "_embedded": {"roles": [{"id": role_id}]},
                        }
                    ]
                }
            },
        )
    )
    respx.get(f"{OPENPROJECT_URL}/api/v3/roles/{role_id}").mock(
        return_value=httpx.Response(
            200,
            json={"id": role_id, "name": "Role", "permissions": permissions},
        )
    )


@pytest.fixture
def stored_diffs(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Replace the diff store; the real one is covered by test_pipeline_flow.py."""
    stored: list[dict] = []

    async def fake_write_diff(db, *, user_id: int, project_id: int, payload: dict):
        stored.append(
            {"user_id": user_id, "project_id": project_id, "payload": payload}
        )
        return SimpleNamespace(version_id=STORED_VERSION_ID, parent_id=None)

    monkeypatch.setattr(diff_store_service, "write_diff", fake_write_diff)
    return stored


@pytest.fixture
def pipeline_client(
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
):
    store = SessionStore()
    retriever_holder = {"results": []}
    op_client = OpenProjectClient(
        base_url=OPENPROJECT_URL,
        api_token="test-op-token",
        max_retries=0,
    )

    class DynamicRetriever:
        def retrieve(self, query: str, k: int = 5) -> list[ScoredCapability]:
            return list(retriever_holder["results"][:k])

    fast_path = FastPathService(
        retriever=DynamicRetriever(),
        threshold=0.80,
        candidate_k=10,
    )

    monkeypatch.setattr(
        normalization_service.config,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            gemini_api_key="test-gemini-key",
            gemini_model="gemini-test",
            gemini_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            gemini_timeout=12,
            # Slow-path tests turn it on with _enable_slow_path().
            slow_path_enabled=False,
        ),
    )

    app.dependency_overrides[get_session_store] = lambda: store
    app.dependency_overrides[dependencies.get_openproject_client] = lambda: op_client
    app.dependency_overrides[dependencies.get_fast_path_service] = lambda: fast_path
    app.dependency_overrides[dependencies.get_capabilities] = lambda: capabilities

    async def no_database():
        yield None

    app.dependency_overrides[dependencies.get_db_session] = no_database

    class EmptyLibrary:
        async def find(self, db, **request) -> None:
            return None

    app.dependency_overrides[dependencies.get_component_library] = EmptyLibrary
    catalogue_service = option_catalogue.CatalogueService(
        option_catalogue.load_snapshot()
    )
    app.dependency_overrides[dependencies.get_option_catalogue] = (
        lambda: catalogue_service
    )

    try:
        with TestClient(app) as client:
            yield client, store, retriever_holder
    finally:
        app.dependency_overrides.clear()


@respx.mock
def test_create_session_resolves_openproject_user(pipeline_client) -> None:
    client, store, _retriever = pipeline_client
    respx.get(f"{OPENPROJECT_URL}/api/v3/users/me").mock(
        return_value=httpx.Response(200, json={"id": 42, "name": "Admin User"})
    )

    response = client.post("/session", json={"project_id": 10})

    assert response.status_code == 201
    body = response.json()
    assert body["user_id"] == 42
    assert isinstance(body["session_id"], str) and body["session_id"]

    stored = store.get_session(body["session_id"])
    assert stored is not None
    assert stored.user_id == 42
    assert stored.project_id == 10


@respx.mock
def test_create_session_maps_openproject_auth_error(pipeline_client) -> None:
    client, _store, _retriever = pipeline_client
    respx.get(f"{OPENPROJECT_URL}/api/v3/users/me").mock(
        return_value=httpx.Response(401, json={"message": "Unauthorized"})
    )

    response = client.post("/session")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "OPENPROJECT_AUTH_ERROR"


WIDGET_SECRET = "widget-secret"


def _use_widget_secret(monkeypatch: pytest.MonkeyPatch, secret: str) -> None:
    patched = normalization_service.config.get_settings().model_copy(
        update={"adaptive_ui_shared_secret": secret}
    )
    monkeypatch.setattr(normalization_service.config, "get_settings", lambda: patched)


def test_create_session_trusts_a_signed_user_assertion(
    pipeline_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, store, _retriever = pipeline_client
    _use_widget_secret(monkeypatch, WIDGET_SECRET)
    assertion = user_assertion.sign(31, int(time.time()) + 600, WIDGET_SECRET)

    response = client.post(
        "/session", json={"project_id": 10, "user_assertion": assertion}
    )

    assert response.status_code == 201
    assert response.json()["user_id"] == 31
    assert store.get_session(response.json()["session_id"]).user_id == 31


@pytest.mark.parametrize(
    "assertion",
    [
        user_assertion.sign(31, 4_000_000_000, "another-secret"),
        user_assertion.sign(31, 4_000_000_000, WIDGET_SECRET).replace("31.", "4.", 1),
        user_assertion.sign(31, 1_000, WIDGET_SECRET),
        "31",
        "not.an.assertion",
    ],
    ids=["wrong-secret", "changed-user", "expired", "no-signature", "garbage"],
)
def test_create_session_rejects_an_invalid_user_assertion(
    pipeline_client, monkeypatch: pytest.MonkeyPatch, assertion: str
) -> None:
    client, store, _retriever = pipeline_client
    _use_widget_secret(monkeypatch, WIDGET_SECRET)

    response = client.post("/session", json={"user_assertion": assertion})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_USER_ASSERTION"
    assert store._sessions == {}


def test_create_session_rejects_assertions_without_a_shared_secret(
    pipeline_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _store, _retriever = pipeline_client
    _use_widget_secret(monkeypatch, "")
    assertion = user_assertion.sign(31, int(time.time()) + 600, "")

    response = client.post("/session", json={"user_assertion": assertion})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_USER_ASSERTION"


@respx.mock
def test_intent_pipeline_returns_ok_and_logs_stage_latencies(
    pipeline_client,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    client, store, retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [ScoredCapability(capability=capabilities[0], score=0.93)]

    updated: list[str] = []
    original_update = store.update_last_accessed

    def track_update(session_id: str) -> None:
        updated.append(session_id)
        original_update(session_id)

    monkeypatch.setattr(store, "update_last_accessed", track_update)

    _mock_openproject_permissions(
        project_id=10,
        role_id=3,
        permissions=["view_work_packages"],
    )
    normalized_intent = {
        "action": "hide",
        "target_capability_id": "column_hide_assignee",
        "destination": None,
        "confidence": 0.95,
        "clarification_question": None,
    }
    respx.post(GEMINI_URL).mock(return_value=_gemini_tool_response(normalized_intent))

    stream = StringIO()
    sink_id = logger.add(stream, serialize=True, level="INFO")
    try:
        response = client.post(
            "/intent",
            json={
                "session_id": session.session_id,
                "raw_text": "Hide the assignee column",
            },
        )
    finally:
        logger.remove(sink_id)

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "intent": normalized_intent,
        "capability": capabilities[0].model_dump(mode="json"),
        "message": capabilities[0].name,
        "version_id": str(STORED_VERSION_ID),
        "ui_change": capabilities[0].ui_change,
        "proposal_id": None,
    }
    assert stored_diffs == [
        {"user_id": 42, "project_id": 10, "payload": capabilities[0].ui_change}
    ]
    assert updated == [session.session_id]

    records = [json.loads(line)["record"] for line in stream.getvalue().splitlines()]
    pipeline_log = next(
        record for record in records if record["message"] == "intent_pipeline_completed"
    )
    for field in (
        "session_ms",
        "permissions_ms",
        "normalize_ms",
        "route_ms",
        "store_ms",
        "total_ms",
    ):
        assert isinstance(pipeline_log["extra"][field], (int, float))
    assert pipeline_log["extra"]["status"] == "ok"
    assert pipeline_log["extra"]["version_id"] == str(STORED_VERSION_ID)


@respx.mock
def test_intent_pipeline_returns_fallback_on_low_confidence_fast_path(
    pipeline_client,
    capabilities: list[Capability],
) -> None:
    client, store, retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)
    # Below the agreement minimum, so the model's choice alone is not enough.
    retriever["results"] = [ScoredCapability(capability=capabilities[0], score=0.45)]

    _mock_openproject_permissions(
        project_id=10,
        role_id=3,
        permissions=["view_work_packages"],
    )
    normalized_intent = {
        "action": "hide",
        "target_capability_id": "column_hide_assignee",
        "destination": None,
        "confidence": 0.91,
        "clarification_question": None,
    }
    respx.post(GEMINI_URL).mock(return_value=_gemini_tool_response(normalized_intent))

    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "Hide the assignee column",
            "project_id": 10,
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "fallback",
        "intent": normalized_intent,
        "capability": None,
        "message": "slow path not available yet",
        "version_id": None,
        "ui_change": None,
        "proposal_id": None,
    }


@respx.mock
def test_intent_pipeline_accepts_low_score_match_the_model_agrees_with(
    pipeline_client,
    capabilities: list[Capability],
    stored_diffs: list[dict],
) -> None:
    client, store, retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [
        ScoredCapability(capability=capabilities[1], score=0.66),
        ScoredCapability(capability=capabilities[0], score=0.64),
    ]

    _mock_openproject_permissions(
        project_id=10,
        role_id=3,
        permissions=["view_work_packages"],
    )
    normalized_intent = {
        "action": "hide",
        "target_capability_id": "column_hide_assignee",
        "destination": None,
        "confidence": 0.9,
        "clarification_question": None,
    }
    respx.post(GEMINI_URL).mock(return_value=_gemini_tool_response(normalized_intent))

    response = client.post(
        "/intent",
        json={"session_id": session.session_id, "raw_text": "hide assignee"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["capability"]["capability_id"] == "column_hide_assignee"
    assert body["ui_change"] == capabilities[0].ui_change
    assert stored_diffs == [
        {"user_id": 42, "project_id": 10, "payload": capabilities[0].ui_change}
    ]


def _use_direct_matches(results: list[ScoredCapability]) -> None:
    app.dependency_overrides[dependencies.get_fast_path_service] = (
        lambda: FastPathService(
            retriever=StubRetriever(results),
            threshold=0.85,
            candidate_k=10,
            direct_match_margin=0.05,
        )
    )


@respx.mock
def test_intent_pipeline_skips_the_model_on_a_clear_match(
    pipeline_client,
    capabilities: list[Capability],
    stored_diffs: list[dict],
) -> None:
    client, store, _retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)
    _use_direct_matches(
        [
            ScoredCapability(capability=capabilities[0], score=0.97),
            ScoredCapability(capability=capabilities[1], score=0.81),
        ]
    )
    _mock_openproject_permissions(
        project_id=10,
        role_id=3,
        permissions=["view_work_packages"],
    )
    gemini = respx.post(GEMINI_URL).mock(
        return_value=httpx.Response(429, json={"error": "rate limited"})
    )

    response = client.post(
        "/intent",
        json={"session_id": session.session_id, "raw_text": "hide assignee"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["intent"] == {
        "action": "hide",
        "target_capability_id": "column_hide_assignee",
        "destination": None,
        "confidence": 0.97,
        "clarification_question": None,
    }
    assert body["ui_change"] == capabilities[0].ui_change
    assert not gemini.called
    assert len(stored_diffs) == 1


@respx.mock
def test_intent_pipeline_asks_the_model_when_matches_are_close(
    pipeline_client,
    capabilities: list[Capability],
) -> None:
    client, store, _retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)
    _use_direct_matches(
        [
            ScoredCapability(capability=capabilities[0], score=0.90),
            ScoredCapability(capability=capabilities[1], score=0.88),
        ]
    )
    _mock_openproject_permissions(
        project_id=10,
        role_id=3,
        permissions=["view_work_packages"],
    )
    normalized_intent = {
        "action": "show",
        "target_capability_id": "column_show_status",
        "destination": None,
        "confidence": 0.9,
        "clarification_question": None,
    }
    gemini = respx.post(GEMINI_URL).mock(
        return_value=_gemini_tool_response(normalized_intent)
    )

    response = client.post(
        "/intent",
        json={"session_id": session.session_id, "raw_text": "status column"},
    )

    assert gemini.called
    body = response.json()
    assert body["status"] == "ok"
    assert body["intent"] == normalized_intent
    # Both are above the threshold; the model's choice breaks the tie.
    assert body["capability"]["capability_id"] == "column_show_status"


@respx.mock
def test_intent_pipeline_returns_fallback_for_gibberish(pipeline_client) -> None:
    client, store, _retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)

    _mock_openproject_permissions(
        project_id=10,
        role_id=3,
        permissions=["view_work_packages"],
    )
    respx.post(GEMINI_URL).mock(
        return_value=_gemini_tool_response(
            {
                "action": "clarify",
                "target_capability_id": None,
                "destination": None,
                "confidence": 0.1,
                "clarification_question": None,
            }
        )
    )

    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "asdf qwer",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "fallback"
    assert body["capability"] is None
    assert body["message"] == "I couldn't understand that request. Try rephrasing."


@respx.mock
def test_intent_pipeline_returns_rejected_on_permission_filtered(
    pipeline_client,
    capabilities: list[Capability],
) -> None:
    client, store, retriever = pipeline_client
    session = store.create_session(user_id=7, project_id=10)
    elevated = capabilities[4]
    retriever["results"] = [ScoredCapability(capability=elevated, score=0.95)]

    _mock_openproject_permissions(
        project_id=10,
        role_id=4,
        permissions=["view_work_packages"],
    )
    normalized_intent = {
        "action": "move",
        "target_capability_id": elevated.capability_id,
        "destination": "sidebar",
        "confidence": 0.94,
        "clarification_question": None,
    }
    respx.post(GEMINI_URL).mock(return_value=_gemini_tool_response(normalized_intent))

    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "Move the project summary widget to the sidebar",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "rejected",
        "intent": normalized_intent,
        "capability": None,
        "message": (
            "You do not have permission to perform this action. "
            'It needs the "Manage dashboards" permission.'
        ),
        "version_id": None,
        "ui_change": None,
        "proposal_id": None,
    }
    openproject_methods = {
        call.request.method
        for call in respx.calls
        if str(call.request.url).startswith(OPENPROJECT_URL)
    }
    assert openproject_methods == {"GET"}


def test_missing_session_id_returns_422(pipeline_client) -> None:
    client, _store, _retriever = pipeline_client

    response = client.post(
        "/intent",
        json={"raw_text": "Create a project plan"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_empty_raw_text_returns_422(pipeline_client) -> None:
    client, store, _retriever = pipeline_client
    session = store.create_session(user_id=42)

    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "",
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_unknown_session_returns_401(pipeline_client) -> None:
    client, _store, _retriever = pipeline_client

    response = client.post(
        "/intent",
        json={
            "session_id": "missing-session",
            "raw_text": "Create a project plan",
        },
    )

    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "code": "SESSION_NOT_FOUND",
            "message": "Session not found",
        }
    }


@respx.mock
def test_destructive_capability_is_rejected_before_permissions(
    pipeline_client,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, store, retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)

    destructive_capability = capabilities[0].model_copy(
        update={"ui_change": {"action": "delete", "target": "assignedTo"}}
    )
    retriever["results"] = [
        ScoredCapability(capability=destructive_capability, score=0.93)
    ]

    def fail_if_permissions_requested(*args, **kwargs):
        pytest.fail("Permissions must not be checked for a rejected capability.")

    monkeypatch.setattr(
        permissions_service, "resolve_permissions", fail_if_permissions_requested
    )

    respx.post(GEMINI_URL).mock(
        return_value=_gemini_tool_response(
            {
                "action": "hide",
                "target_capability_id": "column_hide_assignee",
                "destination": None,
                "confidence": 0.95,
                "clarification_question": None,
            }
        )
    )

    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "Hide the assignee column",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "rejected"
    assert "Destructive action 'delete' is not allowed." in body["message"]


@respx.mock
def test_permissions_stage_failure_maps_to_502(
    pipeline_client,
    capabilities: list[Capability],
) -> None:
    client, store, retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [ScoredCapability(capability=capabilities[0], score=0.93)]

    respx.get(f"{OPENPROJECT_URL}/api/v3/memberships").mock(
        return_value=httpx.Response(500, text="OpenProject down")
    )
    respx.post(GEMINI_URL).mock(
        return_value=_gemini_tool_response(
            {
                "action": "hide",
                "target_capability_id": "column_hide_assignee",
                "destination": None,
                "confidence": 0.95,
                "clarification_question": None,
            }
        )
    )

    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "Hide the assignee column",
        },
    )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "OPENPROJECT_API_ERROR"


@respx.mock
def test_normalization_validation_failure_maps_to_422(pipeline_client) -> None:
    client, store, _retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)
    _mock_openproject_permissions(
        project_id=10,
        role_id=3,
        permissions=["view_work_packages"],
    )
    respx.post(GEMINI_URL).mock(
        return_value=_gemini_tool_response({"action": "invalid_action"})
    )

    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "Hide the assignee column",
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INTENT_VALIDATION_ERROR"


BUSY_RESPONSE = {
    "status": "fallback",
    "intent": normalization_service.busy_intent(),
    "capability": None,
    "message": normalization_service.BUSY_MESSAGE,
    "version_id": None,
    "ui_change": None,
    "proposal_id": None,
}


@respx.mock
def test_no_provider_answering_normalization_says_the_assistant_is_busy(
    pipeline_client, stored_diffs: list[dict]
) -> None:
    client, store, _retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)
    gemini = respx.post(GEMINI_URL).mock(
        return_value=httpx.Response(503, text="Unavailable")
    )

    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "Hide the assignee column",
        },
    )

    assert response.status_code == 200
    assert response.json() == BUSY_RESPONSE
    assert stored_diffs == []
    # The first try and two retries.
    assert gemini.call_count == 3


def test_schema_file_is_loaded() -> None:
    schema = normalization_service.load_intent_schema()

    assert schema["title"] == "Intent"
    assert schema["properties"]["action"]["enum"] == [
        "move",
        "hide",
        "show",
        "reorder",
        "compose",
        "create_component",
        "unsupported",
        "clarify",
    ]


@respx.mock
def test_intent_reads_permissions_with_service_token_not_session_token(
    pipeline_client,
    capabilities: list[Capability],
) -> None:
    client, store, retriever = pipeline_client
    session = store.create_session(
        user_id=31,
        project_id=10,
        api_token="reader-token",
    )
    retriever["results"] = [ScoredCapability(capability=capabilities[0], score=0.93)]
    _mock_openproject_permissions(
        project_id=10,
        role_id=3,
        permissions=["view_work_packages"],
    )
    respx.post(GEMINI_URL).mock(
        return_value=_gemini_tool_response(
            {
                "action": "hide",
                "target_capability_id": "column_hide_assignee",
                "destination": None,
                "confidence": 0.95,
                "clarification_question": None,
            }
        )
    )

    response = client.post(
        "/intent",
        json={"session_id": session.session_id, "raw_text": "Hide the assignee"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    service_auth = httpx.BasicAuth("apikey", "test-op-token")
    expected = next(service_auth.auth_flow(httpx.Request("GET", OPENPROJECT_URL)))
    openproject_calls = [
        call
        for call in respx.calls
        if str(call.request.url).startswith(OPENPROJECT_URL)
    ]
    assert openproject_calls
    for call in openproject_calls:
        assert (
            call.request.headers["Authorization"] == expected.headers["Authorization"]
        )


def _enable_slow_path(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        _env_file=None,
        gemini_api_key="test-gemini-key",
        gemini_model="gemini-test",
        gemini_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        slow_path_enabled=True,
    )
    monkeypatch.setattr(normalization_service.config, "get_settings", lambda: settings)


def _tool_calls_response(*calls: tuple[str, dict]) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"call_{index}",
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": json.dumps(arguments),
                                },
                            }
                            for index, (name, arguments) in enumerate(calls)
                        ],
                    }
                }
            ]
        },
    )


UNSUPPORTED_INTENT = {
    "action": "unsupported",
    "target_capability_id": None,
    "destination": None,
    "confidence": 0.9,
    "clarification_question": None,
}


def _slow_path_replies(base_id: str, target: str) -> list[httpx.Response]:
    return [
        _gemini_tool_response(UNSUPPORTED_INTENT),
        _tool_calls_response(("get_manifest_entry", {"capability_id": base_id})),
        _tool_calls_response(
            (
                "synthesize_component",
                {
                    "base_capability_id": base_id,
                    "name": f"Change {target}",
                    "description": f"Adapted from {base_id} for {target}.",
                    "target": target,
                },
            )
        ),
    ]


@respx.mock
def test_slow_path_handles_a_fast_path_miss_and_passes_governance(
    pipeline_client,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    client, store, retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [ScoredCapability(capability=capabilities[0], score=0.62)]
    _mock_openproject_permissions(permissions=["view_work_packages"])
    gemini = respx.post(GEMINI_URL).mock(
        side_effect=_slow_path_replies("column_hide_assignee", "type")
    )

    response = client.post(
        "/intent",
        json={"session_id": session.session_id, "raw_text": "hide the type column"},
    )

    assert response.status_code == 200
    body = response.json()
    expected_change = {"action": "set_column_visibility", "target": "type"}
    assert body["status"] == "ok"
    assert body["ui_change"] == expected_change
    assert body["version_id"] == str(STORED_VERSION_ID)
    assert body["message"] == "Change type"
    # Same structure as a fast-path response.
    assert set(body["capability"]) == set(capabilities[0].model_dump(mode="json"))
    assert body["capability"]["required_permissions"] == ["view_work_packages"]
    assert body["intent"] == {
        "action": "hide",
        "target_capability_id": "synthesized_column_hide_assignee_type",
        "destination": None,
        "confidence": 0.9,
        "clarification_question": None,
    }
    assert stored_diffs == [
        {"user_id": 42, "project_id": 10, "payload": expected_change}
    ]
    assert gemini.call_count == 3


@respx.mock
def test_slow_path_proposal_cannot_bypass_permissions(
    pipeline_client,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    client, store, retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [ScoredCapability(capability=capabilities[0], score=0.30)]
    _mock_openproject_permissions(permissions=["view_work_packages"])
    # The base needs manage_dashboards, which this user lacks.
    respx.post(GEMINI_URL).mock(
        side_effect=_slow_path_replies("widget_move_project_summary", "news")
    )

    response = client.post(
        "/intent",
        json={"session_id": session.session_id, "raw_text": "move the news widget"},
    )

    body = response.json()
    assert body["status"] == "rejected"
    assert body["capability"] is None
    assert body["message"] == (
        "You do not have permission to perform this action. "
        'It needs the "Manage dashboards" permission.'
    )
    assert stored_diffs == []


@respx.mock
def test_slow_path_failure_returns_the_standard_fallback(
    pipeline_client,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    client, store, retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [ScoredCapability(capability=capabilities[0], score=0.30)]
    respx.post(GEMINI_URL).mock(
        side_effect=[
            _gemini_tool_response(UNSUPPORTED_INTENT),
            httpx.Response(
                200, json={"choices": [{"message": {"content": "Not possible."}}]}
            ),
        ]
    )

    response = client.post(
        "/intent",
        json={"session_id": session.session_id, "raw_text": "what's the weather"},
    )

    assert response.json() == {
        "status": "fallback",
        # Normalization puts its fallback message on unsupported intents.
        "intent": {
            **UNSUPPORTED_INTENT,
            "clarification_question": normalization_service.FALLBACK_MESSAGE,
        },
        "capability": None,
        "message": normalization_service.FALLBACK_MESSAGE,
        "version_id": None,
        "ui_change": None,
        "proposal_id": None,
    }
    assert stored_diffs == []


@respx.mock
def test_no_provider_answering_the_slow_path_says_the_assistant_is_busy(
    pipeline_client,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    client, store, retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [ScoredCapability(capability=capabilities[0], score=0.30)]
    respx.post(GEMINI_URL).mock(
        side_effect=[_gemini_tool_response(UNSUPPORTED_INTENT)]
        + [httpx.Response(429)] * 3
    )

    response = client.post(
        "/intent",
        json={"session_id": session.session_id, "raw_text": "hide the type column"},
    )

    assert response.status_code == 200
    assert response.json() == BUSY_RESPONSE
    assert stored_diffs == []


@respx.mock
def test_slow_path_is_skipped_for_clarifying_questions(
    pipeline_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, store, _retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    session = store.create_session(user_id=42, project_id=10)
    clarify = {
        "action": "clarify",
        "target_capability_id": None,
        "destination": None,
        "confidence": 0.8,
        "clarification_question": "Which column?",
    }
    gemini = respx.post(GEMINI_URL).mock(return_value=_gemini_tool_response(clarify))

    response = client.post(
        "/intent",
        json={"session_id": session.session_id, "raw_text": "hide a column"},
    )

    assert response.json()["message"] == "Which column?"
    assert gemini.call_count == 1


@respx.mock
@pytest.mark.parametrize(
    ("raw_text", "status", "stored_value"),
    [
        ("Move the project summary widget to the bottom", "ok", "bottom"),
        ("Move the project summary widget to the sidebar", "fallback", None),
    ],
)
def test_widget_moves_store_where_the_widget_goes(
    pipeline_client,
    capabilities: list[Capability],
    stored_diffs: list[dict],
    raw_text: str,
    status: str,
    stored_value: str | None,
) -> None:
    client, store, _retriever = pipeline_client
    session = store.create_session(user_id=1, project_id=10)
    move_summary = capabilities[4]
    _use_direct_matches([ScoredCapability(capability=move_summary, score=0.97)])
    _mock_openproject_permissions(
        project_id=10, role_id=1, permissions=["manage_dashboards"]
    )

    response = client.post(
        "/intent", json={"session_id": session.session_id, "raw_text": raw_text}
    )

    body = response.json()
    assert body["status"] == status
    if stored_value is None:
        assert body["ui_change"] is None
        assert body["version_id"] is None
        assert "no sidebar" in body["message"]
        assert stored_diffs == []
    else:
        assert body["ui_change"] == {**move_summary.ui_change, "value": stored_value}
        assert [diff["payload"] for diff in stored_diffs] == [body["ui_change"]]


@respx.mock
@pytest.mark.parametrize(
    ("raw_text", "stored_value"),
    [
        ("show the last two weeks in the work chart", "last_14_days"),
        ("limit the time chart", "last_30_days"),
    ],
)
def test_chart_periods_store_the_requested_value(
    pipeline_client,
    stored_diffs: list[dict],
    raw_text: str,
    stored_value: str,
) -> None:
    client, store, _retriever = pipeline_client
    session = store.create_session(user_id=1, project_id=10)
    date_range = Capability(
        capability_id="time_chart_set_date_range",
        name="Set the work-over-time chart date range",
        description="Limit the work-over-time chart to a period.",
        category="time_charts",
        required_permissions=["view_project", "view_work_packages"],
        ui_change={
            "action": "set_date_range",
            "target": "#time-chart-panel",
            "value": "last_30_days",
        },
    )
    _use_direct_matches([ScoredCapability(capability=date_range, score=0.95)])
    _mock_openproject_permissions(
        project_id=10,
        role_id=1,
        permissions=["view_project", "view_work_packages"],
    )

    response = client.post(
        "/intent", json={"session_id": session.session_id, "raw_text": raw_text}
    )

    body = response.json()
    assert body["status"] == "ok"
    assert body["ui_change"] == {**date_range.ui_change, "value": stored_value}
    assert [diff["payload"] for diff in stored_diffs] == [body["ui_change"]]


def _all_permissions(capabilities: list[Capability]) -> list[str]:
    return sorted(
        {permission for c in capabilities for permission in c.required_permissions}
    )


@respx.mock
def test_no_stored_change_has_an_action_the_widget_cannot_apply(
    pipeline_client,
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    client, store, _retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    manifest = load_manifest()
    app.dependency_overrides[dependencies.get_capabilities] = lambda: manifest
    _mock_openproject_permissions(permissions=_all_permissions(manifest))
    gemini = respx.post(GEMINI_URL).mock(
        return_value=httpx.Response(429, json={"error": "rate limited"})
    )

    unsupported = []
    for capability in manifest:
        session = store.create_session(user_id=1, project_id=10)
        _use_direct_matches([ScoredCapability(capability=capability, score=0.99)])
        body = client.post(
            "/intent",
            json={"session_id": session.session_id, "raw_text": capability.name},
        ).json()
        if not applies(capability):
            unsupported.append(capability.capability_id)
            assert body["status"] == "fallback"
            assert body["version_id"] is None
            assert "can't make that kind of change" in body["message"]

    assert len(unsupported) == 7
    assert len(stored_diffs) == len(manifest) - len(unsupported)
    assert {diff["payload"]["action"] for diff in stored_diffs} <= WIDGET_ACTIONS
    # Understood but not applicable: the slow path is not asked to approximate it.
    assert not gemini.called


def _slow_path_turns(*turns: httpx.Response) -> list[httpx.Response]:
    text = httpx.Response(
        200, json={"choices": [{"message": {"content": "I can't do that."}}]}
    )
    return [_gemini_tool_response(UNSUPPORTED_INTENT), *turns, text]


@respx.mock
@pytest.mark.parametrize(
    ("raw_text", "turns"),
    [
        # Before T4.5 the slow path stretched an unsupported change to fit.
        (
            "Show the grouping row",
            [
                _tool_calls_response(
                    (
                        "get_manifest_entry",
                        {"capability_id": "view_toggle_grouping_row"},
                    )
                )
            ],
        ),
        # Before T4.5 this stored a change the widget could not apply.
        (
            "Show the results table",
            [
                _tool_calls_response(
                    ("get_manifest_entry", {"capability_id": "widget_show_news"})
                ),
                _tool_calls_response(
                    (
                        "synthesize_component",
                        {
                            "base_capability_id": "widget_show_news",
                            "name": "Show the results table",
                            "description": "Show the results table.",
                            "target": "#results-table",
                        },
                    )
                ),
            ],
        ),
    ],
    ids=["grouping-row", "results-table"],
)
def test_out_of_scope_slow_path_requests_store_nothing(
    pipeline_client,
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
    raw_text: str,
    turns: list[httpx.Response],
) -> None:
    client, store, retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    manifest = load_manifest()
    app.dependency_overrides[dependencies.get_capabilities] = lambda: manifest
    session = store.create_session(user_id=1, project_id=10)
    retriever["results"] = [ScoredCapability(capability=manifest[0], score=0.40)]
    gemini = respx.post(GEMINI_URL).mock(side_effect=_slow_path_turns(*turns))

    body = client.post(
        "/intent", json={"session_id": session.session_id, "raw_text": raw_text}
    ).json()

    assert body["status"] == "fallback"
    assert body["message"] == normalization_service.FALLBACK_MESSAGE
    assert body["version_id"] is None
    assert stored_diffs == []
    sent_back = json.loads(gemini.calls[-1].request.content)["messages"][-1]
    assert "error" in json.loads(sent_back["content"])


@respx.mock
@pytest.mark.parametrize(
    ("score", "names_the_capability"), [(0.76, True), (0.45, False)]
)
def test_a_refused_proposal_names_the_closest_capability(
    pipeline_client,
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
    score: float,
    names_the_capability: bool,
) -> None:
    """C-024: the model made up a weekly panel, which the target check refused."""
    client, store, retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    manifest = load_manifest()
    app.dependency_overrides[dependencies.get_capabilities] = lambda: manifest
    by_week = next(c for c in manifest if c.capability_id == "time_chart_group_by_week")
    session = store.create_session(user_id=1, project_id=10)
    retriever["results"] = [ScoredCapability(capability=by_week, score=score)]
    respx.post(GEMINI_URL).mock(
        side_effect=_slow_path_turns(
            _tool_calls_response(
                ("get_manifest_entry", {"capability_id": "time_chart_hide"})
            ),
            _tool_calls_response(
                (
                    "synthesize_component",
                    {
                        "base_capability_id": "time_chart_hide",
                        "name": "Weekly work graph",
                        "description": "Show the weekly work graph.",
                        "target": "#time-chart-panel-weekly",
                    },
                )
            ),
        )
    )

    body = client.post(
        "/intent",
        json={"session_id": session.session_id, "raw_text": "weekly work graph please"},
    ).json()

    assert body["status"] == "fallback"
    assert body["version_id"] is None
    assert stored_diffs == []
    if names_the_capability:
        assert body["message"] == router_service.CLOSEST_SUGGESTION.format(
            name=by_week.name
        )
    else:
        assert body["message"] == normalization_service.FALLBACK_MESSAGE


# Composite views (T4.4)

COMPOSE_INTENT = {
    "action": "compose",
    "target_capability_id": None,
    "destination": None,
    "confidence": 0.9,
    "clarification_question": None,
}


def _compose_replies(*steps: dict) -> list[httpx.Response]:
    return [
        _gemini_tool_response(COMPOSE_INTENT),
        _tool_calls_response(
            ("compose_view", {"name": "My tidy view", "steps": list(steps)})
        ),
    ]


@respx.mock
def test_a_composite_view_is_stored_as_one_version(
    pipeline_client,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    client, store, retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [ScoredCapability(capability=capabilities[1], score=0.70)]
    _mock_openproject_permissions(permissions=["view_work_packages"])
    gemini = respx.post(GEMINI_URL).mock(
        side_effect=_compose_replies(
            {"capability_id": "column_show_status"},
            {"capability_id": "view_switch_to_gantt"},
        )
    )

    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "show the status column and open the gantt chart",
        },
    )

    body = response.json()
    assert body["status"] == "ok"
    assert body["intent"]["action"] == "compose"
    assert body["message"] == "My tidy view"
    assert body["capability"]["description"] == (
        "Show the Status column; Show work packages as a Gantt chart"
    )
    assert body["ui_change"] == {
        "action": "composite",
        "target": "view",
        "value": [capabilities[1].ui_change, capabilities[2].ui_change],
    }
    assert [diff["payload"] for diff in stored_diffs] == [body["ui_change"]]
    assert gemini.call_count == 2


@respx.mock
def test_one_step_failing_a_gate_stores_nothing(
    pipeline_client,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    client, store, retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [ScoredCapability(capability=capabilities[1], score=0.70)]
    # Moving a widget needs manage_dashboards, which this user lacks.
    _mock_openproject_permissions(permissions=["view_work_packages"])
    respx.post(GEMINI_URL).mock(
        side_effect=_compose_replies(
            {"capability_id": "column_show_status"},
            {"capability_id": "widget_move_project_summary"},
        )
    )

    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "show status and put the summary first",
        },
    )

    body = response.json()
    assert body["status"] == "rejected"
    assert body["message"] == (
        "You do not have permission to perform this action. "
        'It needs the "Manage dashboards" permission.'
    )
    assert body["version_id"] is None
    assert stored_diffs == []


@respx.mock
def test_a_request_for_several_changes_does_not_skip_the_model(
    pipeline_client,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    client, store, _retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    session = store.create_session(user_id=42, project_id=10)
    # Clear enough to skip the model if the request asked for one change.
    _use_direct_matches([ScoredCapability(capability=capabilities[0], score=0.97)])
    _mock_openproject_permissions(permissions=["view_work_packages"])
    _normalize, compose = _compose_replies(
        {"capability_id": "column_hide_assignee"},
        {"capability_id": "column_hide_assignee", "target": "type"},
    )
    read = _tool_calls_response(
        ("get_manifest_entry", {"capability_id": "column_hide_assignee"})
    )
    # The slow path composes it at once; normalization is not asked (T5.9).
    gemini = respx.post(GEMINI_URL).mock(side_effect=[read, compose])

    response = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "hide the assignee and the type columns",
        },
    )

    body = response.json()
    assert gemini.call_count == 2
    assert body["status"] == "ok"
    assert body["intent"]["action"] == "compose"
    assert [step["target"] for step in body["ui_change"]["value"]] == [
        "assignedTo",
        "type",
    ]


def _single_choice(capability_id: str) -> httpx.Response:
    return _gemini_tool_response(
        {
            "action": "show",
            "target_capability_id": capability_id,
            "destination": None,
            "confidence": 0.9,
            "clarification_question": None,
        }
    )


@respx.mock
@pytest.mark.parametrize("composes", [True, False])
def test_a_request_for_several_changes_can_still_become_a_composite(
    pipeline_client,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
    composes: bool,
) -> None:
    client, store, retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [ScoredCapability(capability=capabilities[1], score=0.70)]
    _mock_openproject_permissions(permissions=["view_work_packages"])
    # The model picks one change although the request names two.
    slow_path_reply = (
        _tool_calls_response(
            (
                "compose_view",
                {
                    "name": "Status in Gantt",
                    "steps": [
                        {"capability_id": "column_show_status"},
                        {"capability_id": "view_switch_to_gantt"},
                    ],
                },
            )
        )
        if composes
        else httpx.Response(200, json={"choices": [{"message": {"content": "One."}}]})
    )
    # The slow path runs first (T5.9). Normalization runs only when it does not
    # compose.
    gemini = respx.post(GEMINI_URL).mock(
        side_effect=[slow_path_reply, _single_choice("column_show_status")]
    )

    body = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "show the status column, in the gantt chart",
        },
    ).json()

    assert body["status"] == "ok"
    assert gemini.call_count == (1 if composes else 2)
    if composes:
        assert body["ui_change"]["action"] == "composite"
    else:
        assert body["ui_change"] == capabilities[1].ui_change
    assert [diff["payload"] for diff in stored_diffs] == [body["ui_change"]]
    hint = json.loads(gemini.calls[0].request.content)["messages"][1]["content"]
    assert "compose_view" in hint


@respx.mock
def test_a_busy_slow_path_keeps_a_confident_single_change(
    pipeline_client,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    client, store, _retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    session = store.create_session(user_id=42, project_id=10)
    _use_direct_matches([ScoredCapability(capability=capabilities[1], score=0.97)])
    _mock_openproject_permissions(permissions=["view_work_packages"])
    gemini = respx.post(GEMINI_URL).mock(return_value=httpx.Response(503))

    body = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "show the status column, in the gantt chart",
        },
    ).json()

    assert body["status"] == "ok"
    assert body["ui_change"] == capabilities[1].ui_change
    assert [diff["payload"] for diff in stored_diffs] == [body["ui_change"]]
    calls = gemini.call_count

    # Without a confident match the assistant says it is busy; the slow path
    # is not asked twice.
    _use_direct_matches([ScoredCapability(capability=capabilities[1], score=0.70)])
    body = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "show the status column, in the gantt chart",
        },
    ).json()

    assert body["status"] == "fallback"
    assert body["message"] == normalization_service.BUSY_MESSAGE
    assert len(stored_diffs) == 1
    assert gemini.call_count >= calls


QUERY_FORM = json.loads(
    (Path(__file__).parent / "data" / "query_form.json").read_text(encoding="utf-8")
)
IN_PROGRESS = {"field": "status", "operator": "=", "values": ["In progress"]}


def _mock_live_catalogue(statuses: dict[str, int]) -> None:
    """OpenProject's query form, with this instance's statuses."""
    respx.post(f"{OPENPROJECT_URL}/api/v3/queries/form").mock(
        return_value=httpx.Response(200, json=QUERY_FORM)
    )
    respx.get(f"{OPENPROJECT_URL}/api/v3/statuses").mock(
        return_value=httpx.Response(
            200,
            json={
                "_embedded": {
                    "elements": [
                        {"id": status_id, "name": name}
                        for name, status_id in statuses.items()
                    ]
                }
            },
        )
    )


@respx.mock
def test_only_in_progress_then_gantt_stores_this_instances_status_id(
    pipeline_client,
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    """The request that used to fail the schema gate (2026-12-16)."""
    client, store, retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    manifest = load_manifest()
    app.dependency_overrides[dependencies.get_capabilities] = lambda: manifest
    by_id = {capability.capability_id: capability for capability in manifest}
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [
        ScoredCapability(capability=by_id["query_status_in_progress"], score=0.72),
        ScoredCapability(capability=by_id["view_switch_to_gantt"], score=0.70),
    ]
    _mock_openproject_permissions(permissions=["view_work_packages"])
    _mock_live_catalogue({"New": 1, "In progress": 3, "Closed": 12})
    gemini = respx.post(GEMINI_URL).mock(
        side_effect=[
            _tool_calls_response(
                ("get_manifest_entry", {"capability_id": "query_filter_open"})
            ),
            _tool_calls_response(
                (
                    "compose_view",
                    {
                        "name": "In-progress work on a Gantt chart",
                        "steps": [
                            {
                                "capability_id": "query_filter_open",
                                "value": {"filters": [IN_PROGRESS]},
                            },
                            {"capability_id": "view_switch_to_gantt"},
                        ],
                    },
                )
            ),
        ]
    )

    body = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": (
                "filter the work packages to show only in progress packages and "
                "then represent them as a gantt chart"
            ),
        },
    ).json()

    assert body["status"] == "ok", body["message"]
    assert body["ui_change"]["value"] == [
        {
            "action": "set_query",
            "target": "work_packages",
            "value": {
                "filters": [{"field": "status", "operator": "=", "values": ["3"]}]
            },
        },
        by_id["view_switch_to_gantt"].ui_change,
    ]
    assert [diff["payload"] for diff in stored_diffs] == [body["ui_change"]]
    prompt = json.loads(
        json.loads(gemini.calls[0].request.content)["messages"][1]["content"]
    )
    assert "In progress" in prompt["query_options"]["filters"]["status"]["values"]


@respx.mock
def test_a_generated_status_capability_is_applied_without_the_model(
    pipeline_client,
    stored_diffs: list[dict],
) -> None:
    client, store, _retriever = pipeline_client
    manifest = load_manifest()
    in_progress = next(
        c for c in manifest if c.capability_id == "query_status_in_progress"
    )
    session = store.create_session(user_id=42, project_id=10)
    _use_direct_matches([ScoredCapability(capability=in_progress, score=0.95)])
    _mock_openproject_permissions(permissions=["view_work_packages"])
    _mock_live_catalogue({"In progress": 7})
    gemini = respx.post(GEMINI_URL).mock(
        return_value=httpx.Response(429, json={"error": "rate limited"})
    )

    body = client.post(
        "/intent",
        json={
            "session_id": session.session_id,
            "raw_text": "filter the work packages to show only in progress packages",
        },
    ).json()

    assert body["status"] == "ok"
    assert body["ui_change"]["value"]["filters"] == [
        {"field": "status", "operator": "=", "values": ["7"]}
    ]
    assert not gemini.called
    assert stored_diffs[0]["payload"] == body["ui_change"]


@respx.mock
def test_a_status_the_instance_lacks_is_named_instead_of_the_closest_change(
    pipeline_client,
    monkeypatch: pytest.MonkeyPatch,
    stored_diffs: list[dict],
) -> None:
    client, store, retriever = pipeline_client
    _enable_slow_path(monkeypatch)
    manifest = load_manifest()
    app.dependency_overrides[dependencies.get_capabilities] = lambda: manifest
    closed = next(c for c in manifest if c.capability_id == "query_filter_closed")
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [ScoredCapability(capability=closed, score=0.75)]
    _mock_live_catalogue({"New": 1, "In progress": 7, "Closed": 12})
    respx.post(GEMINI_URL).mock(
        side_effect=_slow_path_turns(
            _tool_calls_response(
                ("get_manifest_entry", {"capability_id": "query_filter_closed"})
            ),
            _tool_calls_response(
                (
                    "synthesize_component",
                    {
                        "base_capability_id": "query_filter_closed",
                        "name": "Only work packages being reviewed",
                        "description": "Filter to the In review status.",
                        "target": "work_packages",
                        "value": {
                            "filters": [
                                {
                                    "field": "status",
                                    "operator": "=",
                                    "values": ["In review"],
                                }
                            ]
                        },
                    },
                )
            ),
        )
    )

    body = client.post(
        "/intent",
        json={"session_id": session.session_id, "raw_text": "only the in review ones"},
    ).json()

    assert body["status"] == "fallback"
    assert body["message"] == (
        'There is no status called "In review" here. Pick one of: New, '
        "In progress, Closed."
    )
    assert stored_diffs == []


# New components (T6.6)


@respx.mock
def test_a_request_for_a_new_component_is_recognised_and_stores_nothing(
    pipeline_client, capabilities: list[Capability], stored_diffs: list[dict]
) -> None:
    client, store, retriever = pipeline_client
    session = store.create_session(user_id=42, project_id=10)
    retriever["results"] = [ScoredCapability(capability=capabilities[1], score=0.70)]
    created = {**COMPOSE_INTENT, "action": "create_component"}
    gemini = respx.post(GEMINI_URL).mock(return_value=_gemini_tool_response(created))
    body = {"session_id": session.session_id, "raw_text": "add a card of overdue tasks"}

    response = client.post("/intent", json={**body, "page": "my_page"})

    assert response.json()["status"] == "fallback"
    assert response.json()["intent"] == {**created, "page": "my_page"}
    assert len(gemini.calls) == 1
    assert stored_diffs == []
    assert client.post("/intent", json={**body, "page": "wiki"}).status_code == 422
