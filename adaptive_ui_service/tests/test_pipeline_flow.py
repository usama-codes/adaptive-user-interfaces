# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Full POST /intent flow against a real PostgreSQL diff store.

Only Gemini and OpenProject are mocked (HTTP level); retrieval is stubbed with
fixed scores. Every other stage runs for real.
"""

import json
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from adaptive_ui_service.app.core import dependencies
from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.core.database import create_sessionmaker
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import SessionStore, get_session_store
from adaptive_ui_service.app.db.models import AuditLog, Diff, Version
from adaptive_ui_service.app.main import app
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.retrieval import ScoredCapability
from adaptive_ui_service.app.services import diff_store_service, normalization_service
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.tests.postgres import requires_postgres

pytestmark = [requires_postgres, pytest.mark.asyncio]

OPENPROJECT_URL = "http://openproject.test"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
USER_ID = 42
PROJECT_ID = 10


class Harness:
    def __init__(self, client: httpx.AsyncClient, store: SessionStore) -> None:
        self.client = client
        self.store = store
        self.results: list[ScoredCapability] = []
        self.permissions: list[str] = ["view_work_packages"]

    def retrieve(self, query: str, k: int = 5) -> list[ScoredCapability]:
        return list(self.results[:k])

    async def intent(self, raw_text: str, normalized: dict) -> httpx.Response:
        session = self.store.create_session(user_id=USER_ID, project_id=PROJECT_ID)
        with respx.mock(assert_all_called=False) as mock:
            mock.post(GEMINI_URL).mock(return_value=_gemini_response(normalized))
            mock.get(f"{OPENPROJECT_URL}/api/v3/memberships").mock(
                return_value=httpx.Response(200, json=_membership())
            )
            mock.get(f"{OPENPROJECT_URL}/api/v3/roles/3").mock(
                return_value=httpx.Response(
                    200, json={"id": 3, "permissions": self.permissions}
                )
            )
            return await self.client.post(
                "/intent",
                json={"session_id": session.session_id, "raw_text": raw_text},
            )


def _gemini_response(intent: dict) -> httpx.Response:
    call = {"function": {"name": "normalize_intent", "arguments": json.dumps(intent)}}
    return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [call]}}]})


def _membership() -> dict:
    return {
        "_embedded": {
            "elements": [
                {
                    "_links": {"project": {"href": f"/api/v3/projects/{PROJECT_ID}"}},
                    "_embedded": {"roles": [{"id": 3}]},
                }
            ]
        }
    }


def _intent(capability: Capability, confidence: float = 0.95) -> dict:
    return {
        "action": "hide",
        "target_capability_id": capability.capability_id,
        "destination": None,
        "confidence": confidence,
        "clarification_question": None,
    }


@pytest_asyncio.fixture
async def harness(
    db_engine: AsyncEngine,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Harness]:
    store = SessionStore()
    sessionmaker = create_sessionmaker(db_engine)
    op_client = OpenProjectClient(
        base_url=OPENPROJECT_URL, api_token="service-token", max_retries=0
    )
    monkeypatch.setattr(
        normalization_service.config,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            gemini_api_key="test-gemini-key",
            gemini_model="gemini-test",
            gemini_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            slow_path_enabled=False,
        ),
    )

    async def db_session():
        async with sessionmaker() as session:
            yield session

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        h = Harness(c, store)
        fast_path = FastPathService(retriever=h, threshold=0.80, candidate_k=10)
        app.dependency_overrides.update(
            {
                get_session_store: lambda: store,
                dependencies.get_openproject_client: lambda: op_client,
                dependencies.get_fast_path_service: lambda: fast_path,
                dependencies.get_capabilities: lambda: capabilities,
                dependencies.get_db_session: db_session,
            }
        )
        try:
            yield h
        finally:
            app.dependency_overrides.clear()
            await op_client.close()


async def rows(engine: AsyncEngine, model) -> list:
    async with create_sessionmaker(engine)() as db:
        return list((await db.scalars(select(model))).all())


async def test_approved_intent_is_stored_as_the_active_version(
    harness: Harness, capabilities: list[Capability], db_engine: AsyncEngine
) -> None:
    hide_assignee = capabilities[0]
    harness.results = [ScoredCapability(capability=hide_assignee, score=0.93)]

    response = await harness.intent("Hide the assignee column", _intent(hide_assignee))

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["ui_change"] == hide_assignee.ui_change
    [version] = await rows(db_engine, Version)
    assert str(version.version_id) == body["version_id"]
    assert (version.user_id, version.project_id, version.is_active) == (
        USER_ID,
        PROJECT_ID,
        True,
    )
    [diff] = await rows(db_engine, Diff)
    assert diff.payload == hide_assignee.ui_change
    [entry] = await rows(db_engine, AuditLog)
    assert (entry.action, str(entry.version_id)) == ("apply", body["version_id"])


async def test_approved_intents_build_a_version_chain(
    harness: Harness, capabilities: list[Capability]
) -> None:
    hide_assignee, show_status = capabilities[0], capabilities[1]
    harness.results = [ScoredCapability(capability=hide_assignee, score=0.93)]
    first = (await harness.intent("Hide assignee", _intent(hide_assignee))).json()
    harness.results = [ScoredCapability(capability=show_status, score=0.91)]
    second = (await harness.intent("Show status", _intent(show_status))).json()

    session = harness.store.create_session(user_id=USER_ID, project_id=PROJECT_ID)
    active = await harness.client.get(
        "/diffs/active", params={"session_id": session.session_id}
    )

    assert active.json()["version_id"] == second["version_id"]
    assert [d["payload"] for d in active.json()["diffs"]] == [
        hide_assignee.ui_change,
        show_status.ui_change,
    ]
    assert first["version_id"] != second["version_id"]


async def test_permission_rejection_stores_nothing(
    harness: Harness, capabilities: list[Capability], db_engine: AsyncEngine
) -> None:
    elevated = capabilities[4]
    harness.results = [ScoredCapability(capability=elevated, score=0.95)]

    response = await harness.intent("Move the summary widget", _intent(elevated))

    body = response.json()
    assert body["status"] == "rejected"
    assert (body["version_id"], body["ui_change"], body["capability"]) == (
        None,
        None,
        None,
    )
    assert await rows(db_engine, Version) == []
    assert await rows(db_engine, AuditLog) == []


async def test_safety_rejection_stores_nothing(
    harness: Harness, capabilities: list[Capability], db_engine: AsyncEngine
) -> None:
    destructive = capabilities[0].model_copy(
        update={"ui_change": {"action": "delete", "target": "assignedTo"}}
    )
    harness.results = [ScoredCapability(capability=destructive, score=0.95)]

    response = await harness.intent("Delete the assignee", _intent(destructive))

    assert response.json()["status"] == "rejected"
    assert await rows(db_engine, Version) == []


async def test_low_confidence_fallback_stores_nothing(
    harness: Harness, capabilities: list[Capability], db_engine: AsyncEngine
) -> None:
    # Below the threshold, and the model chose a different capability.
    harness.results = [ScoredCapability(capability=capabilities[0], score=0.61)]

    response = await harness.intent("Hide the assignee", _intent(capabilities[1]))

    body = response.json()
    assert body["status"] == "fallback"
    assert body["version_id"] is None
    assert await rows(db_engine, Version) == []


async def test_clarification_fallback_stores_nothing(
    harness: Harness, db_engine: AsyncEngine
) -> None:
    clarify = {
        "action": "clarify",
        "target_capability_id": None,
        "destination": None,
        "confidence": 0.1,
        "clarification_question": None,
    }

    response = await harness.intent("asdf qwer", clarify)

    assert response.json()["status"] == "fallback"
    assert await rows(db_engine, Version) == []


async def test_store_failure_returns_standard_error_and_stores_nothing(
    harness: Harness,
    capabilities: list[Capability],
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An empty action violates ck_audit_log_action_not_empty, so the write
    # fails after the version and diff rows were flushed.
    monkeypatch.setattr(diff_store_service, "APPLY_ACTION", "")
    harness.results = [ScoredCapability(capability=capabilities[0], score=0.93)]

    response = await harness.intent("Hide the assignee", _intent(capabilities[0]))

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert await rows(db_engine, Version) == []
    assert await rows(db_engine, Diff) == []
