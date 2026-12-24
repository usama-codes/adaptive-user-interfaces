# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Runs the edits a component offers, and undoes them (T7.4).

An edit is sent only when the user's stored component offers it, and always with the
user's own login, never the service account, so OpenProject has the last word. Its
audit row is committed before OpenProject is called.
"""

from __future__ import annotations

import json
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from adaptive_ui_service.app.core import exceptions
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.db.models import ComponentEdit
from adaptive_ui_service.app.models.component_spec import ACTIONS
from adaptive_ui_service.app.services import diff_store_service, permissions_service
from adaptive_ui_service.app.services.data_sources import (
    ACTION_RULES,
    CURRENT_PROJECT,
    spec_violation,
)
from adaptive_ui_service.app.services.governance_service import (
    permission_rejected_message,
    violation_message,
)

PENDING = "pending"
DONE = "done"
REFUSED = "refused"
CONFLICT = "conflict"
UNCONFIRMED = "unconfirmed"
ONE_REVERSAL_INDEX = "uq_component_edits_one_reversal"

_LINKED = {"status": "statuses", "assignee": "users"}
_WINDOW_SECONDS = 60.0

Id = Annotated[int, Field(ge=1, strict=True)]


class _Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Change(_Edit):
    # The version of the row the user saw, so an edit never overwrites a newer one.
    lock_version: int = Field(ge=0, strict=True)


class ChangeStatus(_Change):
    type: Literal["change_status"]
    value: Id


class ChangeAssignee(_Change):
    type: Literal["change_assignee"]
    value: Id | None


class ChangeDate(_Change):
    type: Literal["change_start_date", "change_finish_date"]
    value: date | None


class ChangeProgress(_Change):
    type: Literal["change_progress"]
    value: int = Field(ge=0, le=100, strict=True)


class LogTime(_Edit):
    type: Literal["log_time"]
    hours: float = Field(gt=0, le=24)
    spent_on: date
    activity_id: Id | None = None
    comment: str = Field(default="", max_length=1000)


class AddComment(_Edit):
    type: Literal["add_comment"]
    comment: str = Field(min_length=1, max_length=10000, pattern=r"\S")


Edit = Annotated[
    ChangeStatus | ChangeAssignee | ChangeDate | ChangeProgress | LogTime | AddComment,
    Field(discriminator="type"),
]


@dataclass(frozen=True)
class EditResult:
    edit: ComponentEdit
    # The row after the edit, for the next one; None when it was not changed.
    lock_version: int | None


class EditRateLimiter:
    """At most ``limit`` edits per user in any minute, counted in this process."""

    def __init__(self, limit: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._clock = clock
        self._recent: dict[int, deque[float]] = {}

    def check(self, user_id: int) -> None:
        now = self._clock()
        recent = self._recent.setdefault(user_id, deque())
        while recent and now - recent[0] >= _WINDOW_SECONDS:
            recent.popleft()
        if len(recent) >= self._limit:
            wait = int(_WINDOW_SECONDS - (now - recent[0])) + 1
            raise exceptions.EditRateLimitError(details={"retry_after_seconds": wait})
        recent.append(now)


async def run_edit(
    db: AsyncSession,
    *,
    edit: Edit,
    work_package_id: int,
    component_id: str,
    page: str,
    user_id: int,
    history_project_id: int,
    service_client: OpenProjectClient,
    user_client: OpenProjectClient,
) -> EditResult:
    """Check one edit against the stored component, send it and record it."""
    version_id, spec = await _stored_component(
        db, user_id, history_project_id, page, component_id
    )
    if edit.type not in {item["type"] for item in spec["actions"]}:
        raise exceptions.ActionNotOfferedError()

    access = await permissions_service.resolve_project_access(
        user_id, history_project_id or None, service_client
    )
    violation = spec_violation(spec, access)
    if violation is not None:
        raise exceptions.ActionForbiddenError(violation_message(violation))

    in_project = spec["source"].get("scope", CURRENT_PROJECT) == CURRENT_PROJECT
    row = await _read_work_package(
        user_client, work_package_id, access.project_id if in_project else None
    )
    project_id = _linked_id(row, "project")
    missing = ACTION_RULES[edit.type].requirement.missing(
        access.permissions_by_project.get(project_id, frozenset())
    )
    if missing:
        raise exceptions.ActionForbiddenError(
            permission_rejected_message(sorted(missing))
        )

    field = ACTIONS[edit.type].field
    old_value = None
    if isinstance(edit, _Change):
        old_value = _read_field(row, field)
        if row["lockVersion"] != edit.lock_version:
            raise _conflict(row, field)

    record = await _record(
        db,
        ComponentEdit(
            user_id=user_id,
            project_id=project_id,
            work_package_id=work_package_id,
            action=edit.type,
            field=field,
            old_value=old_value,
            new_value=None,
            version_id=version_id,
            component_id=component_id,
            status=PENDING,
        ),
    )
    rule = ACTION_RULES[edit.type]
    path = rule.endpoint.format(work_package_id=work_package_id)
    reply = await _send(
        db, record, user_client, rule.method, path, _body(edit, row, work_package_id)
    )
    changed = isinstance(edit, _Change)
    new_value = _read_field(reply, field) if changed else _created(edit, reply)
    await _finish(db, record, DONE, new_value)
    return EditResult(record, reply["lockVersion"] if changed else None)


async def reverse_edit(
    db: AsyncSession,
    *,
    edit_id: uuid.UUID,
    user_id: int,
    user_client: OpenProjectClient,
) -> EditResult:
    """Undo one of the user's own edits, only if nothing has changed it since."""
    async with db.begin():
        original = await db.scalar(
            select(ComponentEdit).where(
                ComponentEdit.edit_id == edit_id, ComponentEdit.user_id == user_id
            )
        )
    if original is None:
        raise exceptions.EditNotFoundError()
    if original.status != DONE or original.reverses_id is not None:
        raise exceptions.EditNotReversibleError()
    if original.action == "add_comment":
        raise exceptions.EditNotReversibleError(
            "A comment can't be taken back from here; edit it on the work package"
        )

    if original.field is None:
        method, path, body = await _time_entry_deletion(user_client, original)
    else:
        row = await _read_work_package(user_client, original.work_package_id, None)
        if _identity(_read_field(row, original.field)) != _identity(original.new_value):
            raise _conflict(row, original.field)
        method = "PATCH"
        path = f"/api/v3/work_packages/{original.work_package_id}"
        body = _change_body(original.field, original.old_value, row)

    record = await _record(
        db,
        ComponentEdit(
            user_id=user_id,
            project_id=original.project_id,
            work_package_id=original.work_package_id,
            action=original.action,
            field=original.field,
            old_value=original.new_value,
            new_value=None,
            version_id=original.version_id,
            component_id=original.component_id,
            reverses_id=original.edit_id,
            status=PENDING,
        ),
    )
    reply = await _send(db, record, user_client, method, path, body)
    if original.field is None:
        await _finish(db, record, DONE, None)
        return EditResult(record, None)
    await _finish(db, record, DONE, _read_field(reply, original.field))
    return EditResult(record, reply["lockVersion"])


async def _stored_component(
    db: AsyncSession, user_id: int, project_id: int, page: str, component_id: str
) -> tuple[uuid.UUID, dict[str, Any]]:
    """The spec the user accepted, and the version that stored it."""
    async with db.begin():
        _active, diffs = await diff_store_service.active_chain(
            db, user_id=user_id, project_id=project_id
        )
    specs = diff_store_service.active_components((d.payload for d in diffs), page)
    spec = next((item for item in specs if item["id"] == component_id), None)
    if spec is None:
        raise exceptions.ComponentNotFoundError()
    source = next(
        diff
        for diff in reversed(diffs)
        for step in diff_store_service.change_steps(diff.payload)
        if step["action"] == "add_component" and step["value"] == spec
    )
    return source.version_id, spec


async def _read_work_package(
    client: OpenProjectClient, work_package_id: int, project_id: int | None
) -> dict[str, Any]:
    """The work package as the user sees it; within one project, only if the
    component could show it there (its subprojects included)."""
    path = (
        "/api/v3/work_packages"
        if project_id is None
        else f"/api/v3/projects/{project_id}/work_packages"
    )
    only_this = [{"id": {"operator": "=", "values": [str(work_package_id)]}}]
    try:
        page = await client.get(path, params={"filters": json.dumps(only_this)})
    except exceptions.OpenProjectAPIError as error:
        # An id filter for a work package the user can't see is itself invalid.
        if error.upstream_status_code in (400, 403, 404, 422):
            raise exceptions.WorkPackageNotFoundError() from error
        raise
    rows = page.get("_embedded", {}).get("elements", [])
    row = next((item for item in rows if item["id"] == work_package_id), None)
    if row is None:
        raise exceptions.WorkPackageNotFoundError()
    return row


def _attribute(row: dict[str, Any], field: str) -> str:
    # A milestone has one date instead of a start and a finish.
    return "date" if field in ("startDate", "dueDate") and "date" in row else field


def _linked_id(row: dict[str, Any], name: str) -> int | None:
    href = (row["_links"].get(name) or {}).get("href")
    return int(href.rstrip("/").rsplit("/", 1)[-1]) if href else None


def _read_field(row: dict[str, Any], field: str) -> Any:
    if field not in _LINKED:
        return row.get(_attribute(row, field))
    linked = _linked_id(row, field)
    if linked is None:
        return None
    return {"id": linked, "name": row["_links"][field].get("title")}


def _identity(value: Any) -> Any:
    return value["id"] if isinstance(value, dict) else value


def _conflict(row: dict[str, Any], field: str) -> exceptions.EditConflictError:
    return exceptions.EditConflictError(
        details={
            "field": field,
            "current_value": _read_field(row, field),
            "lock_version": row["lockVersion"],
        }
    )


def _change_body(field: str, value: Any, row: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {"lockVersion": row["lockVersion"]}
    if field in _LINKED:
        linked = _identity(value)
        href = f"/api/v3/{_LINKED[field]}/{linked}" if linked is not None else None
        return {**body, "_links": {field: {"href": href}}}
    return {**body, _attribute(row, field): value}


def _body(edit: Edit, row: dict[str, Any], work_package_id: int) -> dict[str, Any]:
    if isinstance(edit, AddComment):
        return {"comment": {"raw": edit.comment}}
    if isinstance(edit, LogTime):
        minutes = max(round(edit.hours * 60), 1)
        links = {"workPackage": {"href": f"/api/v3/work_packages/{work_package_id}"}}
        if edit.activity_id is not None:
            activity = f"/api/v3/time_entries/activities/{edit.activity_id}"
            links["activity"] = {"href": activity}
        return {
            "hours": f"PT{minutes // 60}H{minutes % 60}M",
            "spentOn": edit.spent_on.isoformat(),
            "comment": {"raw": edit.comment},
            "_links": links,
        }
    value = edit.value.isoformat() if isinstance(edit.value, date) else edit.value
    return _change_body(ACTIONS[edit.type].field, value, row)


def _created(edit: Edit, reply: dict[str, Any]) -> dict[str, Any]:
    """What the audit keeps of a new entry. A comment's text stays in OpenProject."""
    if isinstance(edit, AddComment):
        return {"id": reply["id"]}
    return {key: reply[key] for key in ("id", "hours", "spentOn", "updatedAt")}


async def _time_entry_deletion(
    client: OpenProjectClient, original: ComponentEdit
) -> tuple[str, str, None]:
    path = f"/api/v3/time_entries/{original.new_value['id']}"
    try:
        entry = await client.get(path)
    except exceptions.OpenProjectAPIError as error:
        if error.upstream_status_code != 404:
            raise
        raise exceptions.EditConflictError(
            "That time entry was already deleted; nothing was changed",
            details={"field": None, "current_value": None, "lock_version": None},
        ) from error
    if entry["updatedAt"] != original.new_value["updatedAt"]:
        current = {key: entry[key] for key in ("id", "hours", "spentOn", "updatedAt")}
        raise exceptions.EditConflictError(
            "That time entry was changed since; nothing was changed",
            details={"field": None, "current_value": current, "lock_version": None},
        )
    return "DELETE", path, None


async def _record(db: AsyncSession, record: ComponentEdit) -> ComponentEdit:
    try:
        async with db.begin():
            db.add(record)
    except IntegrityError as error:
        if ONE_REVERSAL_INDEX in str(error.orig):
            raise exceptions.EditNotReversibleError(
                "This edit was already undone"
            ) from error
        raise
    return record


async def _finish(
    db: AsyncSession, record: ComponentEdit, status: str, new_value: Any = None
) -> None:
    async with db.begin():
        record.status = status
        record.new_value = new_value
        db.add(record)


async def _send(
    db: AsyncSession,
    record: ComponentEdit,
    client: OpenProjectClient,
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> dict[str, Any]:
    """Send the write once. Every failure is recorded before it is reported."""
    try:
        return await client.write(method, path, body)
    except exceptions.OpenProjectAuthError as error:
        await _finish(db, record, REFUSED)
        raise exceptions.UserSessionRequiredError() from error
    except exceptions.OpenProjectAPIError as error:
        code = error.upstream_status_code
        if code == 409:
            await _finish(db, record, CONFLICT)
            if record.field is None:
                raise exceptions.EditConflictError() from error
            row = await _read_work_package(client, record.work_package_id, None)
            raise _conflict(row, record.field) from error
        if 400 <= code < 500:
            await _finish(db, record, REFUSED)
            raise exceptions.EditRefusedError(_reason(error)) from error
        await _finish(db, record, UNCONFIRMED)
        raise exceptions.EditUnconfirmedError() from error


def _reason(error: exceptions.OpenProjectAPIError) -> str | None:
    """OpenProject's own words; for several problems, each of them."""
    try:
        body = json.loads(error.response_body)
        nested = body.get("_embedded", {}).get("errors", [])
        messages = [item["message"] for item in nested] or [body["message"]]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return " ".join(dict.fromkeys(messages))[:500]
