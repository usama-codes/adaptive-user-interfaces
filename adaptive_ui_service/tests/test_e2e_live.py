# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""End-to-end tests against a running stack: the service, OpenProject and Postgres.

They are skipped unless ``E2E_BFF_URL`` is set. See ``docs/evaluation/README.md``
for how to start the stack and run them. Each test rolls back the versions it
creates, so the account's active UI state is the same before and after.
"""

import os
from collections.abc import Iterator

import httpx
import pytest

BFF_URL = os.environ.get("E2E_BFF_URL")
PROJECT_ID = int(os.environ.get("E2E_PROJECT_ID", "1"))
ADMIN_TOKEN = os.environ.get("E2E_ADMIN_TOKEN")
VIEWER_TOKEN = os.environ.get("E2E_VIEWER_TOKEN")

HIDE_ASSIGNEE = "Hide the Assignee column from the work package list"
HIDE_STATUS = "Hide the Status column"
MOVE_SUMMARY_WIDGET = "Move the project summary widget to the bottom"
MOVE_TO_SIDEBAR = "Move the project summary widget to the sidebar"
GIBBERISH = "asdf qwer zxcv"

pytestmark = pytest.mark.skipif(
    not BFF_URL, reason="E2E_BFF_URL is not set; the live stack is not running"
)
requires_viewer = pytest.mark.skipif(
    not VIEWER_TOKEN, reason="E2E_VIEWER_TOKEN is not set"
)


@pytest.fixture(scope="module")
def client() -> Iterator[httpx.Client]:
    with httpx.Client(base_url=BFF_URL or "", timeout=120) as http:
        http.get("/health").raise_for_status()
        yield http


class LiveSession:
    def __init__(self, http: httpx.Client, token: str | None) -> None:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = http.post(
            "/session", json={"project_id": PROJECT_ID}, headers=headers
        )
        assert response.status_code == 201, response.text
        self.http = http
        self.session_id: str = response.json()["session_id"]
        self.user_id: int = response.json()["user_id"]
        self.created: list[str] = []

    def intent(self, raw_text: str) -> dict:
        response = self.http.post(
            "/intent", json={"session_id": self.session_id, "raw_text": raw_text}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        if body["version_id"] is not None:
            self.created.append(body["version_id"])
        return body

    def active(self) -> dict:
        response = self.http.get(
            "/diffs/active", params={"session_id": self.session_id}
        )
        assert response.status_code == 200, response.text
        return response.json()

    def audit(self) -> list[dict]:
        response = self.http.get("/diffs/audit", params={"session_id": self.session_id})
        assert response.status_code == 200, response.text
        return response.json()["entries"]

    def rollback(self, version_id: str) -> dict:
        response = self.http.post(
            f"/diffs/{version_id}/rollback", json={"session_id": self.session_id}
        )
        assert response.status_code == 200, response.text
        self.created.remove(version_id)
        return response.json()

    def restore(self) -> None:
        while self.created:
            self.rollback(self.created[-1])


@pytest.fixture
def admin(client: httpx.Client) -> Iterator[LiveSession]:
    session = LiveSession(client, ADMIN_TOKEN)
    yield session
    session.restore()


@pytest.fixture
def viewer(client: httpx.Client) -> Iterator[LiveSession]:
    session = LiveSession(client, VIEWER_TOKEN)
    yield session
    session.restore()


def test_approved_change_is_stored_as_the_active_version(admin: LiveSession) -> None:
    audit_before = len(admin.audit())

    result = admin.intent(HIDE_ASSIGNEE)

    assert result["status"] == "ok"
    assert result["capability"]["capability_id"] == "column_hide_assignee"
    assert result["ui_change"] == {
        "action": "set_column_visibility",
        "target": "assignedTo",
        "value": False,
    }
    active = admin.active()
    assert active["version_id"] == result["version_id"]
    assert active["diffs"][-1]["payload"] == result["ui_change"]
    new_entries = admin.audit()[audit_before:]
    assert [(e["action"], e["version_id"]) for e in new_entries] == [
        ("apply", result["version_id"])
    ]


@requires_viewer
def test_permission_violation_is_blocked_and_stores_nothing(
    viewer: LiveSession,
) -> None:
    active_before = viewer.active()
    audit_before = viewer.audit()

    result = viewer.intent(MOVE_SUMMARY_WIDGET)

    assert result["status"] == "rejected"
    assert result["capability"] is None
    assert result["version_id"] is None
    assert result["ui_change"] is None
    assert viewer.active() == active_before
    assert viewer.audit() == audit_before


@requires_viewer
def test_viewer_can_apply_a_change_their_role_allows(viewer: LiveSession) -> None:
    result = viewer.intent(HIDE_ASSIGNEE)

    assert result["status"] == "ok"
    assert viewer.active()["version_id"] == result["version_id"]


def test_admin_can_apply_the_change_the_viewer_cannot(admin: LiveSession) -> None:
    result = admin.intent(MOVE_SUMMARY_WIDGET)

    assert result["status"] == "ok"
    assert result["capability"]["capability_id"] == "widget_move_project_summary"
    assert result["ui_change"]["value"] == "bottom"


def test_a_move_to_an_area_the_overview_lacks_stores_nothing(
    admin: LiveSession,
) -> None:
    active_before = admin.active()

    result = admin.intent(MOVE_TO_SIDEBAR)

    assert result["status"] == "fallback"
    assert "no sidebar" in result["message"]
    assert result["version_id"] is None
    assert admin.active() == active_before


def test_unclear_request_falls_back_and_stores_nothing(admin: LiveSession) -> None:
    active_before = admin.active()
    audit_before = admin.audit()

    result = admin.intent(GIBBERISH)

    assert result["status"] == "fallback"
    assert result["version_id"] is None
    assert admin.active() == active_before
    assert admin.audit() == audit_before


def test_rollback_restores_the_previous_state(admin: LiveSession) -> None:
    state_before = admin.active()

    first = admin.intent(HIDE_ASSIGNEE)
    second = admin.intent(HIDE_STATUS)
    assert (first["status"], second["status"]) == ("ok", "ok")
    assert admin.active()["version_id"] == second["version_id"]

    undone = admin.rollback(second["version_id"])
    assert undone == {
        "rolled_back_version_id": second["version_id"],
        "version_id": first["version_id"],
    }
    assert admin.active()["version_id"] == first["version_id"]

    admin.rollback(first["version_id"])
    assert admin.active() == state_before
    rollbacks = [e["version_id"] for e in admin.audit() if e["action"] == "rollback"]
    assert rollbacks[-2:] == [second["version_id"], first["version_id"]]
