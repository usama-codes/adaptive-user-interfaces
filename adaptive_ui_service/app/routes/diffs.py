# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from adaptive_ui_service.app.core import exceptions
from adaptive_ui_service.app.core.dependencies import (
    get_capabilities,
    get_db_session,
    get_openproject_client,
    get_option_catalogue,
)
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import (
    Session,
    SessionStore,
    get_session_store,
    require_session,
)
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.component_spec import PAGES, PERSONAL_PAGES
from adaptive_ui_service.app.services import (
    change_scope,
    diff_store_service,
    governance_service,
    option_catalogue,
    permissions_service,
)
from adaptive_ui_service.app.services.router import needs_options

router = APIRouter(prefix="/diffs", tags=["diffs"])

Page = Literal[PAGES]


class DiffWriteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    project_id: int | None = Field(default=None, ge=1)
    diff: dict[str, Any]


class DiffWriteResponse(BaseModel):
    version_id: uuid.UUID
    parent_id: uuid.UUID | None


class RollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)


class RollbackResponse(BaseModel):
    rolled_back_version_id: uuid.UUID
    version_id: uuid.UUID | None


class AuditEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    audit_id: int
    user_id: int
    project_id: int
    action: str
    version_id: uuid.UUID | None
    timestamp: datetime
    change: dict[str, Any] | None = None


class AuditResponse(BaseModel):
    entries: list[AuditEntry]


class StoredDiff(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    diff_id: uuid.UUID
    version_id: uuid.UUID
    payload: dict[str, Any]
    created_at: datetime


class ActiveChainResponse(BaseModel):
    version_id: uuid.UUID | None
    diffs: list[StoredDiff]
    components: list[dict[str, Any]]


def _resolve_project_id(session: Session, project_id: int | None) -> int:
    resolved = project_id if project_id is not None else session.project_id
    if resolved is None:
        raise exceptions.ProjectRequiredError()
    return resolved


def _history_project_id(
    session: Session, project_id: int | None, page: str | None
) -> int:
    """The project whose history a page loads; a page may have none."""
    if page in PERSONAL_PAGES:
        return diff_store_service.NO_PROJECT
    if page is not None and project_id is None and session.project_id is None:
        return diff_store_service.NO_PROJECT
    return _resolve_project_id(session, project_id)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=DiffWriteResponse,
)
async def write_diff(
    body: DiffWriteRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    openproject_client: OpenProjectClient = Depends(get_openproject_client),
    capabilities: list[Capability] = Depends(get_capabilities),
    catalogue_service: option_catalogue.CatalogueService = Depends(
        get_option_catalogue
    ),
    db: AsyncSession = Depends(get_db_session),
) -> DiffWriteResponse:
    """Store a change written directly, after the same gates as a chat request:
    schema, safety, a change the assistant offers, permissions, and options
    the table has (names become this instance's ids)."""
    session = require_session(session_store, body.session_id)
    request.state.session_id = body.session_id
    project_id = _resolve_project_id(session, body.project_id)

    for gate in governance_service.run_governance_gates(
        body.diff, project_scope={project_id}
    ):
        if not gate.passed:
            raise exceptions.DiffRejectedError(
                f"Proposed action rejected: {gate.reason}"
            )

    capability = change_scope.capability_for_change(body.diff, capabilities)
    if capability is None:
        raise exceptions.DiffRejectedError(
            f"Proposed action rejected: {change_scope.NOT_OFFERED_REASON}."
        )
    permission_set = await permissions_service.resolve_permissions(
        user_id=session.user_id, project_id=project_id, client=openproject_client
    )
    verdict = governance_service.govern(capability, permission_set)
    if not verdict.approved:
        raise exceptions.DiffRejectedError(verdict.message)

    payload = body.diff
    if needs_options(payload):
        catalogue = await catalogue_service.get(openproject_client, project_id)
        try:
            payload = catalogue.resolve_change(payload)
        except option_catalogue.OptionError as error:
            logger.bind(reason=str(error)).warning("option_rejected")
            raise exceptions.DiffRejectedError(
                f"Proposed action rejected: {error}"
            ) from error

    version = await diff_store_service.write_diff(
        db, user_id=session.user_id, project_id=project_id, payload=payload
    )
    logger.bind(
        session_id=body.session_id,
        user_id=session.user_id,
        project_id=project_id,
        version_id=str(version.version_id),
    ).info("diff_written")

    return DiffWriteResponse(version_id=version.version_id, parent_id=version.parent_id)


@router.post("/{version_id}/rollback", response_model=RollbackResponse)
async def rollback(
    version_id: uuid.UUID,
    body: RollbackRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    db: AsyncSession = Depends(get_db_session),
) -> RollbackResponse:
    session = require_session(session_store, body.session_id)
    request.state.session_id = body.session_id

    version = await diff_store_service.rollback_version(
        db, user_id=session.user_id, version_id=version_id
    )
    logger.bind(
        session_id=body.session_id,
        user_id=session.user_id,
        project_id=version.project_id,
        version_id=str(version.version_id),
        active_version_id=str(version.parent_id) if version.parent_id else None,
    ).info("diff_rolled_back")

    return RollbackResponse(
        rolled_back_version_id=version.version_id, version_id=version.parent_id
    )


@router.get("/audit", response_model=AuditResponse)
async def read_audit(
    request: Request,
    session_id: str = Query(min_length=1),
    project_id: int | None = Query(default=None, ge=1),
    page: Page | None = Query(default=None),
    session_store: SessionStore = Depends(get_session_store),
    db: AsyncSession = Depends(get_db_session),
) -> AuditResponse:
    session = require_session(session_store, session_id)
    request.state.session_id = session_id
    entries = await diff_store_service.list_audit(
        db,
        user_id=session.user_id,
        project_id=_history_project_id(session, project_id, page),
    )
    return AuditResponse(
        entries=[
            AuditEntry.model_validate(entry).model_copy(update={"change": change})
            for entry, change in entries
        ]
    )


@router.get("/active", response_model=ActiveChainResponse)
async def read_active_chain(
    request: Request,
    session_id: str = Query(min_length=1),
    project_id: int | None = Query(default=None, ge=1),
    page: Page | None = Query(default=None),
    session_store: SessionStore = Depends(get_session_store),
    db: AsyncSession = Depends(get_db_session),
) -> ActiveChainResponse:
    """The changes to replay, and the components they leave on ``page``."""
    session = require_session(session_store, session_id)
    request.state.session_id = session_id
    version_id, diffs = await diff_store_service.active_chain(
        db,
        user_id=session.user_id,
        project_id=_history_project_id(session, project_id, page),
    )
    return ActiveChainResponse(
        version_id=version_id,
        diffs=[StoredDiff.model_validate(diff) for diff in diffs],
        components=diff_store_service.active_components(
            (diff.payload for diff in diffs), page
        ),
    )
