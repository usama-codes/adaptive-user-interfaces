# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Components are stored, replayed, undone and audited like other changes (T6.5)."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine

from adaptive_ui_service.app.core import exceptions
from adaptive_ui_service.app.core.database import create_sessionmaker
from adaptive_ui_service.app.core.dependencies import get_db_session
from adaptive_ui_service.app.core.session import SessionStore, get_session_store
from adaptive_ui_service.app.main import app
from adaptive_ui_service.app.models.component_spec import PERSONAL_PAGES
from adaptive_ui_service.app.services import diff_store_service
from adaptive_ui_service.app.services.diff_store_service import (
    NO_PROJECT,
    active_components,
    scope_project_id,
)
from adaptive_ui_service.app.services.governance_service import run_governance_gates
from adaptive_ui_service.tests.postgres import requires_postgres

EXAMPLES = Path(__file__).parents[1] / "schemas" / "component_examples"
USER = 7
OTHER_USER = 8
PROJECT = 10
HIDE_ASSIGNEE = {
    "action": "set_column_visibility",
    "target": "assignedTo",
    "value": False,
}


def spec(name: str = "open-versions", **changes: Any) -> dict[str, Any]:
    text = (EXAMPLES / f"{name}.json").read_text(encoding="utf-8")
    return {**json.loads(text), **changes}


def add(component: dict[str, Any]) -> dict[str, Any]:
    return {"action": "add_component", "target": component["id"], "value": component}


def remove(component: dict[str, Any]) -> dict[str, Any]:
    return {
        "action": "remove_component",
        "target": component["id"],
        "value": component["page"],
    }


def composite(*steps: dict[str, Any]) -> dict[str, Any]:
    return {"action": "composite", "target": "view", "value": list(steps)}


OVERVIEW = spec()
MEETINGS = spec("upcoming-meetings")
MY_PAGE = spec("my-open-tasks")


# -- replaying ----------------------------------------------------------------


def test_components_are_replayed_in_the_order_they_were_added() -> None:
    changes = [add(OVERVIEW), HIDE_ASSIGNEE, add(MEETINGS)]

    assert active_components(changes) == [OVERVIEW, MEETINGS]
    assert active_components(changes, "meetings") == [MEETINGS]
    assert active_components(changes, "gantt") == []


def test_adding_the_same_id_replaces_the_component_in_place() -> None:
    second = spec(id="second")
    renamed = spec(title="Renamed")

    assert active_components([add(OVERVIEW), add(second), add(renamed)]) == [
        renamed,
        second,
    ]


def test_removing_only_affects_the_named_page() -> None:
    twin = spec(page="meetings")

    assert active_components([add(OVERVIEW), add(twin), remove(twin)]) == [OVERVIEW]
    assert active_components([add(OVERVIEW), remove(twin)]) == [OVERVIEW]


def test_steps_of_a_composite_are_replayed() -> None:
    changes = [
        add(OVERVIEW),
        composite(remove(OVERVIEW), HIDE_ASSIGNEE, add(MEETINGS)),
    ]

    assert active_components(changes) == [MEETINGS]


# -- which history a change belongs to ----------------------------------------


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (HIDE_ASSIGNEE, PROJECT),
        (add(OVERVIEW), PROJECT),
        (composite(HIDE_ASSIGNEE, add(OVERVIEW)), PROJECT),
        *((add(spec(page=page)), NO_PROJECT) for page in sorted(PERSONAL_PAGES)),
        (remove(MY_PAGE), NO_PROJECT),
        (composite(remove(MY_PAGE), add(MY_PAGE)), NO_PROJECT),
    ],
)
def test_personal_pages_are_stored_without_a_project(
    change: dict[str, Any], expected: int
) -> None:
    schema, safety = run_governance_gates(change)
    assert schema.passed and safety.passed

    assert scope_project_id(change, PROJECT) == expected


@pytest.mark.parametrize("project_change", [HIDE_ASSIGNEE, add(OVERVIEW)])
def test_a_change_cannot_mix_personal_and_project_pages(
    project_change: dict[str, Any],
) -> None:
    with pytest.raises(exceptions.DiffRejectedError):
        scope_project_id(composite(add(MY_PAGE), project_change), PROJECT)


# -- through the store and the API --------------------------------------------


@pytest.fixture
def session_store() -> SessionStore:
    return SessionStore()


@pytest_asyncio.fixture
async def client(
    db_engine: AsyncEngine, session_store: SessionStore
) -> AsyncIterator[httpx.AsyncClient]:
    sessionmaker = create_sessionmaker(db_engine)

    async def test_db_session():
        async with sessionmaker() as db:
            yield db

    app.dependency_overrides[get_db_session] = test_db_session
    app.dependency_overrides[get_session_store] = lambda: session_store
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def session_id(session_store: SessionStore) -> str:
    return session_store.create_session(USER, project_id=PROJECT).session_id


async def store(
    engine: AsyncEngine,
    change: dict[str, Any],
    user_id: int = USER,
    project_id: int = PROJECT,
) -> str:
    async with create_sessionmaker(engine)() as db:
        version = await diff_store_service.write_diff(
            db, user_id=user_id, project_id=project_id, payload=change
        )
        return str(version.version_id)


async def read(
    client: httpx.AsyncClient, session_id: str, path: str = "active", **params: Any
) -> dict[str, Any]:
    response = await client.get(
        f"/diffs/{path}", params={"session_id": session_id, **params}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def undo(client: httpx.AsyncClient, session_id: str, version_id: str) -> None:
    response = await client.post(
        f"/diffs/{version_id}/rollback", json={"session_id": session_id}
    )
    assert response.status_code == 200, response.text


@requires_postgres
@pytest.mark.asyncio
async def test_a_page_loads_its_own_components(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    await store(db_engine, add(OVERVIEW))
    latest = await store(db_engine, add(MEETINGS))

    overview = await read(client, session_id, page="project_overview")

    assert overview["components"] == [OVERVIEW]
    assert overview["version_id"] == latest
    assert len(overview["diffs"]) == 2
    assert (await read(client, session_id))["components"] == [OVERVIEW, MEETINGS]
    assert (await read(client, session_id, page="gantt"))["components"] == []


@requires_postgres
@pytest.mark.asyncio
async def test_undo_removes_a_component_and_keeps_its_spec(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    await store(db_engine, HIDE_ASSIGNEE)
    version_id = await store(db_engine, add(OVERVIEW))

    await undo(client, session_id, version_id)

    active = await read(client, session_id, page="project_overview")
    assert active["components"] == []
    assert [diff["payload"] for diff in active["diffs"]] == [HIDE_ASSIGNEE]
    entries = (await read(client, session_id, "audit"))["entries"]
    assert [(entry["action"], entry["change"]) for entry in entries] == [
        ("apply", HIDE_ASSIGNEE),
        ("apply", add(OVERVIEW)),
        ("rollback", add(OVERVIEW)),
    ]


@requires_postgres
@pytest.mark.asyncio
async def test_undo_brings_back_a_removed_or_replaced_component(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    await store(db_engine, add(OVERVIEW))
    for change in (remove(OVERVIEW), add(spec(title="Renamed"))):
        version_id = await store(db_engine, change)
        assert (await read(client, session_id))["components"] != [OVERVIEW]

        await undo(client, session_id, version_id)

        assert (await read(client, session_id))["components"] == [OVERVIEW]


@requires_postgres
@pytest.mark.asyncio
@pytest.mark.parametrize("component", [OVERVIEW, MY_PAGE], ids=["project", "personal"])
async def test_components_never_reach_another_user(
    client: httpx.AsyncClient,
    session_id: str,
    session_store: SessionStore,
    db_engine: AsyncEngine,
    component: dict[str, Any],
) -> None:
    version_id = await store(db_engine, add(component))
    other = session_store.create_session(OTHER_USER, project_id=PROJECT).session_id
    page = component["page"]

    assert (await read(client, session_id, page=page))["components"] == [component]
    assert await read(client, other, page=page) == {
        "version_id": None,
        "diffs": [],
        "components": [],
    }
    assert (await read(client, other, "audit", page=page))["entries"] == []
    response = await client.post(
        f"/diffs/{version_id}/rollback", json={"session_id": other}
    )
    assert response.status_code == 404


@requires_postgres
@pytest.mark.asyncio
async def test_components_stay_in_their_project(
    client: httpx.AsyncClient, session_id: str, db_engine: AsyncEngine
) -> None:
    await store(db_engine, add(OVERVIEW))

    other = await read(client, session_id, project_id=11, page="project_overview")

    assert other["components"] == []


@requires_postgres
@pytest.mark.asyncio
async def test_my_page_loads_and_undoes_its_components_without_a_project(
    client: httpx.AsyncClient,
    session_id: str,
    session_store: SessionStore,
    db_engine: AsyncEngine,
) -> None:
    project_version = await store(db_engine, add(OVERVIEW))
    version_id = await store(db_engine, add(MY_PAGE))
    no_project = session_store.create_session(USER).session_id

    for session in (no_project, session_id):
        my_page = await read(client, session, page="my_page")
        assert my_page["components"] == [MY_PAGE]
        assert my_page["version_id"] == version_id
    assert (await read(client, session_id))["version_id"] == project_version
    [entry] = (await read(client, no_project, "audit", page="my_page"))["entries"]
    assert entry["change"] == add(MY_PAGE)

    await undo(client, no_project, version_id)

    assert (await read(client, no_project, page="my_page"))["components"] == []
    assert (await read(client, session_id))["components"] == [OVERVIEW]


@requires_postgres
@pytest.mark.asyncio
async def test_a_page_outside_a_project_loads_the_personal_history(
    client: httpx.AsyncClient, session_store: SessionStore, db_engine: AsyncEngine
) -> None:
    await store(db_engine, add(MEETINGS), project_id=NO_PROJECT)
    no_project = session_store.create_session(USER).session_id

    assert (await read(client, no_project, page="meetings"))["components"] == [MEETINGS]

    response = await client.get("/diffs/active", params={"session_id": no_project})
    assert response.json()["error"]["code"] == "PROJECT_REQUIRED"


@requires_postgres
@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["active", "audit"])
async def test_an_unknown_page_is_a_validation_error(
    client: httpx.AsyncClient, session_id: str, path: str
) -> None:
    response = await client.get(
        f"/diffs/{path}", params={"session_id": session_id, "page": "admin"}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
