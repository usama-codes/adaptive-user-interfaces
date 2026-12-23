# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from adaptive_ui_service.app.core.database import create_sessionmaker
from adaptive_ui_service.app.core.dependencies import (
    get_capabilities,
    get_db_session,
    get_openproject_client,
)
from adaptive_ui_service.app.core.session import SessionStore, get_session_store
from adaptive_ui_service.app.db.models import AuditLog, Diff, Version
from adaptive_ui_service.app.main import app
from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.services import diff_store_service, permissions_service
from adaptive_ui_service.app.services.permissions_service import PermissionSet
from adaptive_ui_service.tests.postgres import requires_postgres

pytestmark = [requires_postgres, pytest.mark.asyncio]

USER_ID = 7
PROJECT_ID = 10
HIDE_ASSIGNEE = {"action": "set_column_visibility", "target": "assignedTo"}
SHOW_STATUS = {"action": "set_column_visibility", "target": "status", "value": True}
GANTT_VIEW = {"action": "select_view", "target": "work_packages", "value": "gantt"}


@pytest.fixture
def session_store() -> SessionStore:
    return SessionStore()


@pytest.fixture
def permissions(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The permissions every user holds in every project; tests may change them."""
    granted = ["view_project", "view_work_packages", "manage_dashboards"]

    async def resolve_permissions(*, user_id, project_id, client):
        return PermissionSet(
            user_id=user_id, project_id=project_id, permissions=list(granted)
        )

    monkeypatch.setattr(permissions_service, "resolve_permissions", resolve_permissions)
    return granted


@pytest_asyncio.fixture
async def client(
    db_engine: AsyncEngine, session_store: SessionStore, permissions: list[str]
) -> AsyncIterator[httpx.AsyncClient]:
    sessionmaker = create_sessionmaker(db_engine)
    capabilities = load_manifest()

    async def test_db_session():
        async with sessionmaker() as db_session:
            yield db_session

    app.dependency_overrides[get_db_session] = test_db_session
    app.dependency_overrides[get_session_store] = lambda: session_store
    app.dependency_overrides[get_capabilities] = lambda: capabilities
    app.dependency_overrides[get_openproject_client] = lambda: None
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def session_id(session_store: SessionStore) -> str:
    return session_store.create_session(
        user_id=USER_ID, project_id=PROJECT_ID
    ).session_id


async def store(
    engine: AsyncEngine,
    diff: dict,
    *,
    user_id: int = USER_ID,
    project_id: int = PROJECT_ID,
) -> dict:
    """Store a diff the way an approved chat request does."""
    async with create_sessionmaker(engine)() as db:
        version = await diff_store_service.write_diff(
            db, user_id=user_id, project_id=project_id, payload=diff
        )
        parent_id = version.parent_id
        return {
            "version_id": str(version.version_id),
            "parent_id": str(parent_id) if parent_id is not None else None,
        }


async def all_rows(engine: AsyncEngine, model) -> list:
    async with create_sessionmaker(engine)() as db:
        return list((await db.scalars(select(model))).all())


async def test_the_write_endpoint_is_gone(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    """Changes are stored only by an approved chat request or suggestion, never
    by a diff the client writes itself."""
    response = await client.post(
        "/diffs", json={"session_id": session_id, "diff": HIDE_ASSIGNEE}
    )

    assert response.status_code == 404
    assert await all_rows(db_engine, Version) == []


async def test_first_write_creates_active_root_version(db_engine: AsyncEngine) -> None:
    stored = await store(db_engine, HIDE_ASSIGNEE)

    assert stored["parent_id"] is None
    [version] = await all_rows(db_engine, Version)
    assert str(version.version_id) == stored["version_id"]
    assert (version.user_id, version.project_id, version.is_active) == (
        USER_ID,
        PROJECT_ID,
        True,
    )
    [diff] = await all_rows(db_engine, Diff)
    assert diff.payload == HIDE_ASSIGNEE
    [entry] = await all_rows(db_engine, AuditLog)
    assert (entry.action, entry.version_id) == ("apply", version.version_id)


async def test_three_writes_form_a_parent_chain(db_engine: AsyncEngine) -> None:
    ids = [
        (await store(db_engine, diff))["version_id"]
        for diff in (HIDE_ASSIGNEE, SHOW_STATUS, GANTT_VIEW)
    ]

    versions = {str(v.version_id): v for v in await all_rows(db_engine, Version)}
    first, second, third = (versions[version_id] for version_id in ids)
    assert first.parent_id is None
    assert second.parent_id == first.version_id
    assert third.parent_id == second.version_id
    assert [v.is_active for v in (first, second, third)] == [False, False, True]
    assert len(await all_rows(db_engine, AuditLog)) == 3


async def test_writes_in_other_projects_start_their_own_chain(
    db_engine: AsyncEngine,
) -> None:
    await store(db_engine, HIDE_ASSIGNEE)
    stored = await store(db_engine, SHOW_STATUS, project_id=11)

    assert stored["parent_id"] is None
    active = [v for v in await all_rows(db_engine, Version) if v.is_active]
    assert sorted(v.project_id for v in active) == [PROJECT_ID, 11]


async def test_failed_write_rolls_back_every_row(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await store(db_engine, HIDE_ASSIGNEE)
    # An empty action violates ck_audit_log_action_not_empty, so the audit
    # insert fails after the version and diff rows were flushed.
    monkeypatch.setattr(diff_store_service, "APPLY_ACTION", "")

    with pytest.raises(IntegrityError):
        await store(db_engine, SHOW_STATUS)

    [version] = await all_rows(db_engine, Version)
    assert str(version.version_id) == first["version_id"]
    assert version.is_active
    assert len(await all_rows(db_engine, Diff)) == 1
    assert len(await all_rows(db_engine, AuditLog)) == 1


async def test_audit_lists_own_entries_in_order(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    ids = [
        (await store(db_engine, diff))["version_id"]
        for diff in (HIDE_ASSIGNEE, SHOW_STATUS)
    ]
    await store(db_engine, GANTT_VIEW, user_id=8)
    await store(db_engine, GANTT_VIEW, project_id=11)

    response = await client.get(
        "/diffs/audit", params={"session_id": session_id, "project_id": PROJECT_ID}
    )

    assert response.status_code == 200
    entries = response.json()["entries"]
    assert [entry["version_id"] for entry in entries] == ids
    assert {(e["user_id"], e["project_id"], e["action"]) for e in entries} == {
        (USER_ID, PROJECT_ID, "apply")
    }


async def test_active_chain_is_empty_without_history(
    client: httpx.AsyncClient, session_id: str
) -> None:
    response = await client.get("/diffs/active", params={"session_id": session_id})

    assert response.status_code == 200
    assert response.json() == {"version_id": None, "diffs": [], "components": []}


async def test_active_chain_lists_diffs_from_root(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    for diff in (HIDE_ASSIGNEE, SHOW_STATUS, GANTT_VIEW):
        last = await store(db_engine, diff)

    response = await client.get("/diffs/active", params={"session_id": session_id})

    body = response.json()
    assert body["version_id"] == last["version_id"]
    assert [d["payload"] for d in body["diffs"]] == [
        HIDE_ASSIGNEE,
        SHOW_STATUS,
        GANTT_VIEW,
    ]


async def test_active_chain_follows_the_active_pointer(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    first, second, _third = [
        await store(db_engine, diff)
        for diff in (HIDE_ASSIGNEE, SHOW_STATUS, GANTT_VIEW)
    ]
    async with create_sessionmaker(db_engine)() as db, db.begin():
        await db.execute(update(Version).values(is_active=False))
        await db.execute(
            update(Version)
            .where(Version.version_id == second["version_id"])
            .values(is_active=True)
        )

    response = await client.get("/diffs/active", params={"session_id": session_id})

    body = response.json()
    assert body["version_id"] == second["version_id"]
    assert [d["version_id"] for d in body["diffs"]] == [
        first["version_id"],
        second["version_id"],
    ]


async def test_next_write_after_rollback_branches_from_active_version(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    first = await store(db_engine, HIDE_ASSIGNEE)
    await store(db_engine, SHOW_STATUS)
    async with create_sessionmaker(db_engine)() as db, db.begin():
        await db.execute(update(Version).values(is_active=False))
        await db.execute(
            update(Version)
            .where(Version.version_id == first["version_id"])
            .values(is_active=True)
        )

    stored = await store(db_engine, GANTT_VIEW)

    assert stored["parent_id"] == first["version_id"]


async def rollback(
    client: httpx.AsyncClient, session_id: str, version_id: str
) -> httpx.Response:
    return await client.post(
        f"/diffs/{version_id}/rollback", json={"session_id": session_id}
    )


async def active_chain(client: httpx.AsyncClient, session_id: str) -> dict:
    response = await client.get("/diffs/active", params={"session_id": session_id})
    return response.json()


async def test_rollback_restores_the_previous_version(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    _first, second, third = [
        await store(db_engine, diff)
        for diff in (HIDE_ASSIGNEE, SHOW_STATUS, GANTT_VIEW)
    ]

    response = await rollback(client, session_id, third["version_id"])

    assert response.status_code == 200
    assert response.json() == {
        "rolled_back_version_id": third["version_id"],
        "version_id": second["version_id"],
    }
    chain = await active_chain(client, session_id)
    assert chain["version_id"] == second["version_id"]
    assert [d["payload"] for d in chain["diffs"]] == [HIDE_ASSIGNEE, SHOW_STATUS]
    # History is kept: the rolled-back version and its diff still exist.
    assert len(await all_rows(db_engine, Version)) == 3
    assert len(await all_rows(db_engine, Diff)) == 3


async def test_rollback_is_written_to_the_audit_trail(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    applied = await store(db_engine, HIDE_ASSIGNEE)
    await rollback(client, session_id, applied["version_id"])

    response = await client.get("/diffs/audit", params={"session_id": session_id})

    entries = response.json()["entries"]
    assert [(e["action"], e["version_id"]) for e in entries] == [
        ("apply", applied["version_id"]),
        ("rollback", applied["version_id"]),
    ]


async def test_rolling_back_the_root_returns_the_default_state(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    root = await store(db_engine, HIDE_ASSIGNEE)

    response = await rollback(client, session_id, root["version_id"])

    assert response.status_code == 200
    assert response.json() == {
        "rolled_back_version_id": root["version_id"],
        "version_id": None,
    }
    assert await active_chain(client, session_id) == {
        "version_id": None,
        "diffs": [],
        "components": [],
    }
    [version] = await all_rows(db_engine, Version)
    assert not version.is_active


async def test_repeated_undo_walks_back_the_chain(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    first, second, third = [
        await store(db_engine, diff)
        for diff in (HIDE_ASSIGNEE, SHOW_STATUS, GANTT_VIEW)
    ]

    await rollback(client, session_id, third["version_id"])
    response = await rollback(client, session_id, second["version_id"])

    assert response.json()["version_id"] == first["version_id"]
    assert (await active_chain(client, session_id))["version_id"] == first["version_id"]


async def test_write_after_rollback_branches_from_the_restored_version(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    first = await store(db_engine, HIDE_ASSIGNEE)
    second = await store(db_engine, SHOW_STATUS)
    await rollback(client, session_id, second["version_id"])

    stored = await store(db_engine, GANTT_VIEW)

    assert stored["parent_id"] == first["version_id"]


async def test_rollback_of_unknown_version_returns_404(
    client: httpx.AsyncClient, session_id: str
) -> None:
    response = await rollback(
        client, session_id, "00000000-0000-0000-0000-000000000000"
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "VERSION_NOT_FOUND"


async def test_rollback_of_another_users_version_returns_404(
    client: httpx.AsyncClient,
    session_id: str,
    db_engine: AsyncEngine,
    session_store: SessionStore,
) -> None:
    other = session_store.create_session(user_id=8, project_id=PROJECT_ID)
    theirs = await store(db_engine, HIDE_ASSIGNEE, user_id=8)

    response = await rollback(client, session_id, theirs["version_id"])

    assert response.status_code == 404
    assert (await active_chain(client, other.session_id))["version_id"] == theirs[
        "version_id"
    ]


async def test_rollback_of_inactive_version_is_refused(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    first = await store(db_engine, HIDE_ASSIGNEE)
    second = await store(db_engine, SHOW_STATUS)

    response = await rollback(client, session_id, first["version_id"])

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "VERSION_NOT_ACTIVE"
    assert (await active_chain(client, session_id))["version_id"] == second[
        "version_id"
    ]


async def test_failed_rollback_changes_nothing(
    client: httpx.AsyncClient,
    session_id: str,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await store(db_engine, HIDE_ASSIGNEE)
    second = await store(db_engine, SHOW_STATUS)
    # An empty action violates ck_audit_log_action_not_empty, so the audit
    # insert fails after the active pointer was moved.
    monkeypatch.setattr(diff_store_service, "ROLLBACK_ACTION", "")

    response = await rollback(client, session_id, second["version_id"])

    assert response.status_code == 500
    assert (await active_chain(client, session_id))["version_id"] == second[
        "version_id"
    ]
    assert len(await all_rows(db_engine, AuditLog)) == 2


async def test_rollback_requires_a_session(client: httpx.AsyncClient) -> None:
    response = await rollback(client, "missing", "00000000-0000-0000-0000-000000000000")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "SESSION_NOT_FOUND"


async def test_rollback_of_malformed_version_id_is_a_validation_error(
    client: httpx.AsyncClient, session_id: str
) -> None:
    response = await rollback(client, session_id, "not-a-uuid")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
