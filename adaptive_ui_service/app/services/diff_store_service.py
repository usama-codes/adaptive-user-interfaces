# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import literal, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from adaptive_ui_service.app.core import exceptions
from adaptive_ui_service.app.db.models import AuditLog, Diff, Version

APPLY_ACTION = "apply"
ROLLBACK_ACTION = "rollback"
ONE_ACTIVE_INDEX = "uq_versions_one_active_per_scope"


async def write_diff(
    db: AsyncSession,
    *,
    user_id: int,
    project_id: int,
    payload: dict[str, Any],
) -> Version:
    """Store an approved diff as the new active version of its scope.

    The version, its diff and the audit row commit together or not at all.
    """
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
) -> Sequence[AuditLog]:
    result = await db.scalars(
        select(AuditLog)
        .where(AuditLog.user_id == user_id, AuditLog.project_id == project_id)
        .order_by(AuditLog.timestamp, AuditLog.audit_id)
    )
    return result.all()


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
