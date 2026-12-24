# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Edits made through a component, and undoing them (T7.4)."""

import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from adaptive_ui_service.app.core import dependencies, exceptions
from adaptive_ui_service.app.core.config import settings
from adaptive_ui_service.app.core.database import create_sessionmaker
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import SessionStore, get_session_store
from adaptive_ui_service.app.db.models import ComponentEdit
from adaptive_ui_service.app.main import app
from adaptive_ui_service.app.services import diff_store_service
from adaptive_ui_service.app.services.action_service import EditRateLimiter
from adaptive_ui_service.tests.postgres import requires_postgres
from scripts.fake_openproject import SERVICE_TOKEN, FakeOpenProject

pytestmark = [requires_postgres, pytest.mark.asyncio]

EXAMPLES = Path(__file__).parents[1] / "schemas" / "component_examples"
URL = "http://openproject.actions"
ORIGIN = settings.openproject_origin
USER, OTHER_USER = 42, 43
PROJECT, OTHER_PROJECT, FOREIGN_PROJECT = 10, 11, 12
TASK, MILESTONE, ELSEWHERE, FOREIGN = 100, 101, 200, 300
EDITOR = [
    "view_work_packages",
    "edit_work_packages",
    "log_time",
    "view_time_entries",
    "add_work_package_comments",
]


def _spec(block: str, *actions: str, **source: Any) -> dict[str, Any]:
    shown = {
        "change_status": "status",
        "change_assignee": "assignee",
        "change_start_date": "startDate",
        "change_finish_date": "dueDate",
        "change_progress": "percentageDone",
    }
    spec: dict[str, Any] = {
        "spec_version": 2,
        "id": f"my-{block}",
        "page": "work_packages",
        "slot": "page_top",
        "title": "My work",
        "block": block,
        "source": {"name": "work_packages", "scope": "current_project", **source},
        "fields": [{"field": "subject"}]
        + [{"field": shown[name]} for name in actions if name in shown],
        "actions": [{"type": name} for name in actions],
    }
    if block == "card":
        spec["card"] = {"mode": "list"}
    return spec


TABLE = _spec(
    "table",
    "change_status",
    "change_assignee",
    "change_start_date",
    "change_finish_date",
    "change_progress",
)
CARD = _spec("card", "log_time", "add_comment")

# Each action: the component, the request and the values before and after.
CHANGES = {
    "change_status": (7, {"id": 1, "name": "New"}, {"id": 7, "name": "In progress"}),
    "change_assignee": (43, None, {"id": 43, "name": "User 43"}),
    "change_start_date": ("2027-01-05", "2027-01-04", "2027-01-05"),
    "change_finish_date": ("2027-01-09", "2027-01-08", "2027-01-09"),
    "change_progress": (60, 0, 60),
}
LOG_TIME = {"type": "log_time", "hours": 1.5, "spent_on": "2027-01-05"}
COMMENT = {"type": "add_comment", "comment": "Done by Friday"}


class Harness:
    def __init__(self, client: httpx.AsyncClient, engine: AsyncEngine) -> None:
        self.client = client
        self.engine = engine
        self.store = SessionStore()
        self.openproject = FakeOpenProject(
            {
                USER: {PROJECT: list(EDITOR), OTHER_PROJECT: list(EDITOR)},
                OTHER_USER: {PROJECT: list(EDITOR), FOREIGN_PROJECT: list(EDITOR)},
            }
        )
        self.openproject.add(TASK, PROJECT)
        self.openproject.add(MILESTONE, PROJECT, date="2027-01-15")
        for name in ("startDate", "dueDate"):
            del self.openproject.work_packages[MILESTONE][name]
        self.openproject.add(ELSEWHERE, OTHER_PROJECT)
        self.openproject.add(FOREIGN, FOREIGN_PROJECT)

    async def store_change(
        self, payload: dict[str, Any], user: int = USER, project: int = PROJECT
    ) -> uuid.UUID:
        async with create_sessionmaker(self.engine)() as db:
            version = await diff_store_service.write_diff(
                db, user_id=user, project_id=project, payload=payload
            )
        return version.version_id

    async def add(self, spec: dict[str, Any], user: int = USER) -> uuid.UUID:
        change = {"action": "add_component", "target": spec["id"], "value": spec}
        return await self.store_change(change, user)

    async def post(
        self,
        path: str,
        body: dict[str, Any],
        user: int = USER,
        cookie: str | None = None,
        origin: str | None = ORIGIN,
        session_id: str | None = None,
    ) -> httpx.Response:
        session_id = session_id or self.store.create_session(user, PROJECT).session_id
        cookie = f"user-{user}" if cookie is None else cookie
        headers = {"Cookie": f"_open_project_session={cookie}"} if cookie else {}
        if origin:
            headers["Origin"] = origin
        with respx.mock(assert_all_called=False) as mock:
            mock.route(host="openproject.actions").mock(side_effect=self.openproject)
            return await self.client.post(
                path, json={"session_id": session_id, **body}, headers=headers
            )

    async def run(
        self,
        action: dict[str, Any],
        component: str = "my-table",
        work_package: int = TASK,
        **options: Any,
    ) -> httpx.Response:
        body = {
            "page": options.pop("page", "work_packages"),
            "component_id": component,
            "work_package_id": work_package,
            "action": action,
        }
        return await self.post("/actions/run", body, **options)

    async def undo(self, edit_id: str, **options: Any) -> httpx.Response:
        return await self.post(f"/actions/{edit_id}/reverse", {}, **options)

    async def edits(self) -> list[ComponentEdit]:
        async with create_sessionmaker(self.engine)() as db:
            query = select(ComponentEdit).order_by(ComponentEdit.created_at)
            return list((await db.scalars(query)).all())


@pytest_asyncio.fixture
async def harness(
    db_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Harness]:
    monkeypatch.setattr(settings, "openproject_url", URL)
    service = OpenProjectClient(base_url=URL, api_token=SERVICE_TOKEN, max_retries=0)
    sessionmaker = create_sessionmaker(db_engine)

    async def test_db_session():
        async with sessionmaker() as db:
            yield db

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        harness = Harness(client, db_engine)
        limiter = EditRateLimiter(1000)
        app.dependency_overrides.update(
            {
                dependencies.get_db_session: test_db_session,
                dependencies.get_openproject_client: lambda: service,
                dependencies.get_edit_limiter: lambda: limiter,
                get_session_store: lambda: harness.store,
            }
        )
        yield harness
        app.dependency_overrides.clear()
    await service.close()


def _change(name: str, value: Any = None, lock_version: int = 3) -> dict[str, Any]:
    value = CHANGES[name][0] if value is None else value
    return {"type": name, "value": value, "lock_version": lock_version}


def _code(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


# -- allowed ------------------------------------------------------------------


@pytest.mark.parametrize("name", CHANGES)
async def test_a_change_is_made_as_the_user_and_recorded(
    harness: Harness, name: str
) -> None:
    version_id = await harness.add(TABLE)

    response = await harness.run(_change(name))

    assert response.status_code == 200, response.text
    _value, old, new = CHANGES[name]
    body = response.json()
    assert (body["old_value"], body["new_value"]) == (old, new)
    assert body["lock_version"] == 4
    (write,) = harness.openproject.writes
    assert (write["method"], write["user"]) == ("PATCH", USER)
    assert write["body"]["lockVersion"] == 3
    (edit,) = await harness.edits()
    assert (edit.user_id, edit.project_id, edit.work_package_id) == (
        USER,
        PROJECT,
        TASK,
    )
    assert (edit.version_id, edit.component_id) == (version_id, "my-table")
    assert (edit.old_value, edit.new_value, edit.status) == (old, new, "done")


async def test_time_is_logged(harness: Harness) -> None:
    await harness.add(CARD)

    response = await harness.run({**LOG_TIME, "activity_id": 2}, "my-card")

    assert response.status_code == 200, response.text
    (write,) = harness.openproject.writes
    assert write["body"]["hours"] == "PT1H30M"
    links = write["body"]["_links"]
    assert links["workPackage"]["href"] == f"/api/v3/work_packages/{TASK}"
    assert links["activity"]["href"] == "/api/v3/time_entries/activities/2"
    assert response.json()["new_value"]["hours"] == "PT1H30M"


async def test_a_comment_is_added_without_keeping_its_text(harness: Harness) -> None:
    await harness.add(CARD)

    response = await harness.run(COMMENT, "my-card")

    assert response.status_code == 200, response.text
    assert list(harness.openproject.comments.values()) == ["Done by Friday"]
    (edit,) = await harness.edits()
    assert edit.new_value == {"id": response.json()["new_value"]["id"]}


@pytest.mark.parametrize("name", ["change_start_date", "change_finish_date"])
async def test_a_milestone_has_one_date(harness: Harness, name: str) -> None:
    await harness.add(TABLE)

    response = await harness.run(_change(name), work_package=MILESTONE)

    assert response.json()["old_value"] == "2027-01-15"
    assert harness.openproject.work_packages[MILESTONE]["date"] == CHANGES[name][0]


async def test_an_assignee_and_a_date_can_be_cleared(harness: Harness) -> None:
    await harness.add(TABLE)
    harness.openproject.work_packages[TASK]["assignee"] = 43
    nothing = {"value": None, "lock_version": 3}

    assert (
        await harness.run({"type": "change_assignee", **nothing})
    ).status_code == 200
    nothing["lock_version"] = 4
    response = await harness.run({"type": "change_finish_date", **nothing})

    assert response.status_code == 200, response.text
    fields = harness.openproject.work_packages[TASK]
    assert (fields["assignee"], fields["dueDate"]) == (None, None)


async def test_a_bearer_session_uses_its_own_token(harness: Harness) -> None:
    await harness.add(TABLE)
    session = harness.store.create_session(USER, PROJECT, api_token=f"user-{USER}")

    response = await harness.run(
        _change("change_status"),
        session_id=session.session_id,
        cookie="",
        origin=None,
    )

    assert response.status_code == 200, response.text
    assert harness.openproject.writes[0]["user"] == USER


# -- refused before OpenProject is asked to write -------------------------------


async def _refused(harness: Harness, response: httpx.Response, *expected: Any) -> None:
    assert _code(response) == expected
    assert harness.openproject.writes == []
    assert await harness.edits() == []


@pytest.mark.parametrize(
    ("spec", "action", "permission"),
    [(_spec("table", name), _change(name), "edit_work_packages") for name in CHANGES]
    + [
        (_spec("card", "log_time"), LOG_TIME, "log_time"),
        (_spec("card", "add_comment"), COMMENT, "add_work_package_comments"),
    ],
    ids=[*CHANGES, "log_time", "add_comment"],
)
async def test_a_lost_permission_refuses_the_edit(
    harness: Harness, spec: dict, action: dict, permission: str
) -> None:
    await harness.add(spec)
    harness.openproject.members[USER][PROJECT].remove(permission)

    response = await harness.run(action, spec["id"])

    await _refused(harness, response, 403, "ACTION_FORBIDDEN")


async def test_the_work_packages_own_project_decides(harness: Harness) -> None:
    await harness.add(_spec("table", "change_status", scope="all_projects"))
    harness.openproject.members[USER][OTHER_PROJECT] = ["view_work_packages"]

    response = await harness.run(_change("change_status"), work_package=ELSEWHERE)

    await _refused(harness, response, 403, "ACTION_FORBIDDEN")


async def test_an_action_the_component_does_not_offer(harness: Harness) -> None:
    await harness.add(_spec("table", "change_status"))

    response = await harness.run(_change("change_assignee"))

    await _refused(harness, response, 422, "ACTION_NOT_OFFERED")


async def test_a_read_only_component_offers_nothing(harness: Harness) -> None:
    await harness.add({**_spec("table"), "spec_version": 1})

    response = await harness.run(_change("change_status"))

    await _refused(harness, response, 422, "ACTION_NOT_OFFERED")


async def test_only_an_accepted_component_can_edit(harness: Harness) -> None:
    await harness.add(TABLE, user=OTHER_USER)

    response = await harness.run(_change("change_status"))

    await _refused(harness, response, 404, "COMPONENT_NOT_FOUND")


async def test_a_removed_component_can_no_longer_edit(harness: Harness) -> None:
    await harness.add(TABLE)
    await harness.store_change(
        {"action": "remove_component", "target": "my-table", "value": "work_packages"}
    )

    response = await harness.run(_change("change_status"))

    await _refused(harness, response, 404, "COMPONENT_NOT_FOUND")


async def test_the_newest_spec_with_an_id_counts(harness: Harness) -> None:
    await harness.add(TABLE)
    await harness.add(_spec("table", "change_progress"))

    response = await harness.run(_change("change_status"))

    await _refused(harness, response, 422, "ACTION_NOT_OFFERED")


@pytest.mark.parametrize("scope", ["current_project", "all_projects"])
@pytest.mark.parametrize("target", [ELSEWHERE, FOREIGN, 999])
async def test_a_work_package_the_component_cannot_show(
    harness: Harness, scope: str, target: int
) -> None:
    if (scope, target) == ("all_projects", ELSEWHERE):
        pytest.skip("this one is shown")
    await harness.add(_spec("table", "change_status", scope=scope))

    response = await harness.run(_change("change_status"), work_package=target)

    await _refused(harness, response, 404, "WORK_PACKAGE_NOT_FOUND")


@pytest.mark.parametrize(
    "login",
    [
        {"cookie": ""},
        {"cookie": "expired"},
        {"cookie": f"user-{OTHER_USER}"},
        {"cookie": SERVICE_TOKEN},
        {"origin": "https://evil.example"},
        {"origin": None},
    ],
    ids=["none", "expired", "other user", "service", "other site", "no origin"],
)
async def test_the_edit_needs_the_users_own_login(
    harness: Harness, login: dict[str, Any]
) -> None:
    await harness.add(TABLE)

    response = await harness.run(_change("change_status"), **login)

    await _refused(harness, response, 401, "USER_SESSION_REQUIRED")


@pytest.mark.parametrize(
    "action",
    [
        {"type": "delete", "value": 1, "lock_version": 3},
        {"type": "change_status", "value": "7", "lock_version": 3},
        {"type": "change_status", "value": None, "lock_version": 3},
        {"type": "change_status", "value": 7},
        {"type": "change_progress", "value": 101, "lock_version": 3},
        {"type": "change_finish_date", "value": "soon", "lock_version": 3},
        {"type": "change_status", "value": 7, "lock_version": 3, "subject": "x"},
        {"type": "log_time", "hours": 0, "spent_on": "2027-01-05"},
        {"type": "log_time", "hours": 25, "spent_on": "2027-01-05"},
        {"type": "add_comment", "comment": "  "},
    ],
)
async def test_a_malformed_action(harness: Harness, action: dict) -> None:
    await harness.add(TABLE)

    await _refused(harness, await harness.run(action), 422, "VALIDATION_ERROR")


async def test_edits_are_limited_per_user() -> None:
    now = [0.0]
    limiter = EditRateLimiter(2, clock=lambda: now[0])
    limiter.check(USER)
    now[0] = 20.0
    limiter.check(USER)
    limiter.check(OTHER_USER)

    with pytest.raises(exceptions.EditRateLimitError) as refused:
        limiter.check(USER)
    assert refused.value.details == {"retry_after_seconds": 41}

    now[0] = 60.0
    limiter.check(USER)


# -- refused or lost by OpenProject ---------------------------------------------


@pytest.mark.parametrize("name", CHANGES)
async def test_a_stale_row_is_a_conflict(harness: Harness, name: str) -> None:
    await harness.add(TABLE)
    harness.openproject.work_packages[TASK]["lockVersion"] = 5

    response = await harness.run(_change(name))

    assert response.json()["error"]["details"] == {
        "field": {
            "change_status": "status",
            "change_assignee": "assignee",
            "change_start_date": "startDate",
            "change_finish_date": "dueDate",
            "change_progress": "percentageDone",
        }[name],
        "current_value": CHANGES[name][1],
        "lock_version": 5,
    }
    await _refused(harness, response, 409, "EDIT_CONFLICT")


async def test_a_conflict_while_saving_is_not_retried(harness: Harness) -> None:
    await harness.add(TABLE)
    harness.openproject.next_write = httpx.Response(409, json={"message": "Conflict"})

    response = await harness.run(_change("change_status"))

    assert _code(response) == (409, "EDIT_CONFLICT")
    assert len(harness.openproject.writes) == 1
    (edit,) = await harness.edits()
    assert (edit.status, edit.new_value) == ("conflict", None)


async def test_openprojects_reason_is_passed_on(harness: Harness) -> None:
    await harness.add(TABLE)
    errors = [{"message": "Status is invalid."}, {"message": "Finish date is late."}]
    harness.openproject.next_write = httpx.Response(
        422, json={"message": "Multiple", "_embedded": {"errors": errors}}
    )

    response = await harness.run(_change("change_status"))

    assert _code(response) == (422, "EDIT_REFUSED")
    message = response.json()["error"]["message"]
    assert message == "Status is invalid. Finish date is late."
    assert [edit.status for edit in await harness.edits()] == ["refused"]


@pytest.mark.parametrize(
    "lost", [httpx.ReadTimeout("slow"), httpx.Response(503, text="down")]
)
async def test_a_lost_reply_is_sent_once_and_recorded(
    harness: Harness, lost: Any
) -> None:
    await harness.add(CARD)
    harness.openproject.next_write = lost

    response = await harness.run(LOG_TIME, "my-card")

    assert _code(response) == (502, "EDIT_UNCONFIRMED")
    assert len(harness.openproject.writes) == 1
    assert [edit.status for edit in await harness.edits()] == ["unconfirmed"]


# -- undo -----------------------------------------------------------------------


@pytest.mark.parametrize("name", CHANGES)
async def test_undo_writes_the_old_value_back(harness: Harness, name: str) -> None:
    await harness.add(TABLE)
    before = dict(harness.openproject.work_packages[TASK])
    edit = (await harness.run(_change(name))).json()

    response = await harness.undo(edit["edit_id"])

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["reverses_id"] == edit["edit_id"]
    assert (body["old_value"], body["new_value"]) == (
        edit["new_value"],
        edit["old_value"],
    )
    after = harness.openproject.work_packages[TASK]
    assert {**after, "lockVersion": 3} == before
    again = await harness.undo(edit["edit_id"])
    assert _code(again)[1] in ("EDIT_CONFLICT", "EDIT_NOT_REVERSIBLE")
    assert len(harness.openproject.writes) == 2


@pytest.mark.parametrize("name", CHANGES)
async def test_undo_after_someone_elses_change_is_a_conflict(
    harness: Harness, name: str
) -> None:
    await harness.add(TABLE)
    edit = (await harness.run(_change(name))).json()
    others = {
        "status": 12,
        "assignee": 42,
        "startDate": "2027-02-01",
        "dueDate": "2027-02-01",
        "percentageDone": 90,
    }
    fields = harness.openproject.work_packages[TASK]
    fields[edit["field"]] = others[edit["field"]]
    fields["lockVersion"] += 1

    response = await harness.undo(edit["edit_id"])

    assert _code(response) == (409, "EDIT_CONFLICT")
    assert fields[edit["field"]] == others[edit["field"]]
    assert len(harness.openproject.writes) == 1


async def test_undo_keeps_a_later_change_to_another_field(harness: Harness) -> None:
    await harness.add(TABLE)
    edit = (await harness.run(_change("change_status"))).json()
    fields = harness.openproject.work_packages[TASK]
    fields.update(percentageDone=90, lockVersion=9)

    assert (await harness.undo(edit["edit_id"])).status_code == 200
    assert (fields["status"], fields["percentageDone"]) == (1, 90)


async def test_undoing_logged_time_deletes_the_entry(harness: Harness) -> None:
    await harness.add(CARD)
    edit = (await harness.run(LOG_TIME, "my-card")).json()

    response = await harness.undo(edit["edit_id"])

    assert response.status_code == 200, response.text
    assert harness.openproject.time_entries == {}
    again = await harness.undo(edit["edit_id"])
    assert _code(again) == (409, "EDIT_CONFLICT")


async def test_a_time_entry_changed_since_is_kept(harness: Harness) -> None:
    await harness.add(CARD)
    edit = (await harness.run(LOG_TIME, "my-card")).json()
    entry = harness.openproject.time_entries[edit["new_value"]["id"]]
    entry.update(hours="PT4H", updatedAt="2027-01-06T08:00:00Z")

    response = await harness.undo(edit["edit_id"])

    assert _code(response) == (409, "EDIT_CONFLICT")
    assert response.json()["error"]["details"]["current_value"]["hours"] == "PT4H"
    assert harness.openproject.time_entries != {}


async def test_a_comment_cannot_be_undone(harness: Harness) -> None:
    await harness.add(CARD)
    edit = (await harness.run(COMMENT, "my-card")).json()

    response = await harness.undo(edit["edit_id"])

    assert _code(response) == (422, "EDIT_NOT_REVERSIBLE")
    assert len(harness.openproject.comments) == 1


async def test_only_the_users_own_done_edits_can_be_undone(harness: Harness) -> None:
    await harness.add(TABLE)
    edit = (await harness.run(_change("change_status"))).json()

    others = await harness.undo(edit["edit_id"], user=OTHER_USER)
    unknown = await harness.undo(str(uuid.uuid4()))
    undo = (await harness.undo(edit["edit_id"])).json()
    undo_of_undo = await harness.undo(undo["edit_id"])

    assert _code(others) == _code(unknown) == (404, "EDIT_NOT_FOUND")
    assert _code(undo_of_undo) == (422, "EDIT_NOT_REVERSIBLE")


async def test_every_editable_example_can_run_its_actions(harness: Harness) -> None:
    offered = {}
    for path in sorted(EXAMPLES.glob("*.json")):
        spec = json.loads(path.read_text(encoding="utf-8"))
        offered[spec["id"]] = [item["type"] for item in spec["actions"]]
        if spec["actions"]:
            await harness.add(spec)
            for item in spec["actions"]:
                lock = harness.openproject.work_packages[TASK]["lockVersion"]
                action = {"log_time": LOG_TIME, "add_comment": COMMENT}.get(
                    item["type"]
                ) or _change(item["type"], lock_version=lock)
                response = await harness.run(action, spec["id"], page=spec["page"])
                assert response.status_code == 200, (spec["id"], response.text)
    assert sum(bool(actions) for actions in offered.values()) == 6
