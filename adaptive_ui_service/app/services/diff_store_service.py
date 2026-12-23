# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import literal, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from adaptive_ui_service.app.core import exceptions
from adaptive_ui_service.app.db.models import AuditLog, Diff, Version
from adaptive_ui_service.app.models.component_spec import PERSONAL_PAGES

APPLY_ACTION = "apply"
ROLLBACK_ACTION = "rollback"
ONE_ACTIVE_INDEX = "uq_versions_one_active_per_scope"

# The project_id of changes made where there is no project, such as My Page.
# OpenProject ids start at 1.
NO_PROJECT = 0

MIXED_SCOPE_MESSAGE = (
    "Proposed action rejected: My Page and time tracking belong to no project, so "
    "they can't be changed together with a project's pages."
)


def change_steps(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return payload["value"] if payload["action"] == "composite" else [payload]


def _component_page(step: dict[str, Any]) -> str | None:
    if step["action"] == "add_component":
        return step["value"]["page"]
    if step["action"] == "remove_component":
        return step["value"]
    return None


def scope_project_id(payload: dict[str, Any], project_id: int) -> int:
    """The project whose history the change belongs to.

    A component on a personal page is stored without one, wherever the user asked
    for it, because that page loads its changes without a project.
    """
    personal = {
        _component_page(step) in PERSONAL_PAGES for step in change_steps(payload)
    }
    if personal == {True, False}:
        raise exceptions.DiffRejectedError(MIXED_SCOPE_MESSAGE)
    return NO_PROJECT if personal == {True} else project_id


def component_project_id(payload: dict[str, Any], project_id: int | None) -> int:
    """Where to store a component asked for in this project, or in none."""
    if project_id is None and _component_page(payload) == "project_overview":
        raise exceptions.ProjectRequiredError()
    return scope_project_id(payload, project_id or NO_PROJECT)


def active_components(
    payloads: Iterable[dict[str, Any]], page: str | None = None
) -> list[dict[str, Any]]:
    """The specs left after replaying the changes, on one page or on all of them.

    Adding an id the page already has replaces that component in place.
    """
    components: dict[tuple[str, str], dict[str, Any]] = {}
    for payload in payloads:
        for step in change_steps(payload):
            key = (_component_page(step), step["target"])
            if step["action"] == "add_component":
                components[key] = step["value"]
            elif step["action"] == "remove_component":
                components.pop(key, None)
    return [spec for spec in components.values() if page in (None, spec["page"])]


async def write_diff(
    db: AsyncSession,
    *,
    user_id: int,
    project_id: int,
    payload: dict[str, Any],
) -> Version:
    """Store an approved diff as the new active version of its scope.

    The version, its diff and the audit row commit together or not at all. See
    ``scope_project_id`` for the project it is stored under.
    """
    project_id = scope_project_id(payload, project_id)
    try:
        async with db.begin():
            current = await db.scalar(
                select(Version)
                .where(
                    Version.user_id == user_id,
                    Version.project_id == project_id,
                    Version.is_active,
                )
                .with_for_update()
            )
            if current is not None:
                current.is_active = False
                # The unique active index is not deferrable, so the old version
                # must be deactivated before the new one is inserted.
                await db.flush()

            version = Version(
                user_id=user_id,
                project_id=project_id,
                parent_id=current.version_id if current is not None else None,
                is_active=True,
            )
            db.add(version)
            await db.flush()

            db.add(Diff(version_id=version.version_id, payload=payload))
            db.add(
                AuditLog(
                    user_id=user_id,
                    project_id=project_id,
                    action=APPLY_ACTION,
                    version_id=version.version_id,
                )
            )
    except IntegrityError as exc:
        if ONE_ACTIVE_INDEX in str(exc.orig):
            raise exceptions.DiffWriteConflictError() from exc
        raise

    return version


async def rollback_version(
    db: AsyncSession,
    *,
    user_id: int,
    version_id: uuid.UUID,
) -> Version:
    """Make the parent of the user's active version the active one.

    Rolling back a root version leaves no active version, which is the default
    (no-diff) state. No version or diff is deleted. The pointer change and the
    audit row commit together or not at all. Returns the rolled-back version.
    """
    try:
        async with db.begin():
            version = await db.scalar(
                select(Version)
                .where(Version.version_id == version_id, Version.user_id == user_id)
                .with_for_update()
            )
            if version is None:
                raise exceptions.VersionNotFoundError()
            if not version.is_active:
                raise exceptions.VersionNotActiveError()

            version.is_active = False
            # Deactivate first: the unique active index is not deferrable.
            await db.flush()

            if version.parent_id is not None:
                parent = await db.get(Version, version.parent_id)
                parent.is_active = True

            db.add(
                AuditLog(
                    user_id=user_id,
                    project_id=version.project_id,
                    action=ROLLBACK_ACTION,
                    version_id=version.version_id,
                )
            )
    except IntegrityError as exc:
        if ONE_ACTIVE_INDEX in str(exc.orig):
            raise exceptions.DiffWriteConflictError() from exc
        raise

    return version


async def list_audit(
    db: AsyncSession, *, user_id: int, project_id: int
) -> Sequence[tuple[AuditLog, dict[str, Any] | None]]:
    """The scope's audit rows, each with the change its version made."""
    result = await db.execute(
        select(AuditLog, Diff.payload)
        .outerjoin(Diff, Diff.version_id == AuditLog.version_id)
        .where(AuditLog.user_id == user_id, AuditLog.project_id == project_id)
        .order_by(AuditLog.timestamp, AuditLog.audit_id)
    )
    return result.tuples().all()


async def active_chain(
    db: AsyncSession, *, user_id: int, project_id: int
) -> tuple[uuid.UUID | None, Sequence[Diff]]:
    """Return the active version id and the diffs from the root up to it."""
    chain = (
        select(Version.version_id, Version.parent_id, literal(0).label("depth"))
        .where(
            Version.user_id == user_id,
            Version.project_id == project_id,
            Version.is_active,
        )
        .cte("chain", recursive=True)
    )
    chain = chain.union_all(
        select(Version.version_id, Version.parent_id, chain.c.depth + 1).join(
            chain, Version.version_id == chain.c.parent_id
        )
    )

    active_version_id = await db.scalar(
        select(chain.c.version_id).where(chain.c.depth == 0)
    )
    if active_version_id is None:
        return None, []

    diffs = await db.scalars(
        select(Diff)
        .join(chain, Diff.version_id == chain.c.version_id)
        .order_by(chain.c.depth.desc(), Diff.created_at, Diff.diff_id)
    )
    return active_version_id, diffs.all()
