# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from adaptive_ui_service.app.core import config, dependencies, exceptions
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import (
    Session,
    SessionStore,
    get_session_store,
    require_session,
)
from adaptive_ui_service.app.models.component_spec import ID_PATTERN, PAGES
from adaptive_ui_service.app.routes.diffs import history_project_id
from adaptive_ui_service.app.services import action_service

router = APIRouter(prefix="/actions", tags=["actions"])


class RunActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    project_id: int | None = Field(default=None, ge=1)
    page: Literal[PAGES]
    component_id: str = Field(pattern=ID_PATTERN)
    work_package_id: int = Field(ge=1, strict=True)
    action: action_service.Edit


class ReverseActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)


class EditResponse(BaseModel):
    edit_id: uuid.UUID
    reverses_id: uuid.UUID | None
    action: str
    work_package_id: int
    field: str | None
    old_value: Any
    new_value: Any
    lock_version: int | None


@asynccontextmanager
async def _client_for_user(
    request: Request, session: Session
) -> AsyncIterator[OpenProjectClient]:
    """A client that acts as the session's user, and never as the service account."""
    if session.api_token is not None:
        client = OpenProjectClient(api_token=session.api_token)
    else:
        settings = config.get_settings()
        cookie = request.cookies.get(settings.openproject_session_cookie)
        # OpenProject checks where a request comes from; forwarding the cookie skips
        # that check, so it is made here.
        origin = request.headers.get("origin")
        if not cookie or origin != settings.openproject_origin.rstrip("/"):
            raise exceptions.UserSessionRequiredError()
        client = OpenProjectClient(session_cookie=cookie)
    try:
        try:
            user = await client.get("/api/v3/users/me")
        except exceptions.OpenProjectAuthError as error:
            raise exceptions.UserSessionRequiredError() from error
        if user.get("id") != session.user_id:
            raise exceptions.UserSessionRequiredError()
        yield client
    finally:
        await client.close()


def _respond(session_id: str, result: action_service.EditResult) -> EditResponse:
    edit = result.edit
    logger.bind(
        session_id=session_id,
        user_id=edit.user_id,
        project_id=edit.project_id,
        work_package_id=edit.work_package_id,
        action=edit.action,
        edit_id=str(edit.edit_id),
        reverses_id=str(edit.reverses_id) if edit.reverses_id else None,
    ).info("component_edit_done")
    return EditResponse(
        edit_id=edit.edit_id,
        reverses_id=edit.reverses_id,
        action=edit.action,
        work_package_id=edit.work_package_id,
        field=edit.field,
        old_value=edit.old_value,
        new_value=edit.new_value,
        lock_version=result.lock_version,
    )


@router.post("/run", response_model=EditResponse)
async def run_action(
    body: RunActionRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    service_client: OpenProjectClient = Depends(dependencies.get_openproject_client),
    limiter: action_service.EditRateLimiter = Depends(dependencies.get_edit_limiter),
    db: AsyncSession = Depends(dependencies.get_db_session),
) -> EditResponse:
    """Make one edit that a component on the user's page offers."""
    session = require_session(session_store, body.session_id)
    request.state.session_id = body.session_id
    project_id = history_project_id(session, body.project_id, body.page)
    limiter.check(session.user_id)
    async with _client_for_user(request, session) as user_client:
        result = await action_service.run_edit(
            db,
            edit=body.action,
            work_package_id=body.work_package_id,
            component_id=body.component_id,
            page=body.page,
            user_id=session.user_id,
            history_project_id=project_id,
            service_client=service_client,
            user_client=user_client,
        )
    return _respond(body.session_id, result)


@router.post("/{edit_id}/reverse", response_model=EditResponse)
async def reverse_action(
    edit_id: uuid.UUID,
    body: ReverseActionRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    limiter: action_service.EditRateLimiter = Depends(dependencies.get_edit_limiter),
    db: AsyncSession = Depends(dependencies.get_db_session),
) -> EditResponse:
    """Write the old value back, if the edit is still what OpenProject holds."""
    session = require_session(session_store, body.session_id)
    request.state.session_id = body.session_id
    limiter.check(session.user_id)
    async with _client_for_user(request, session) as user_client:
        result = await action_service.reverse_edit(
            db, edit_id=edit_id, user_id=session.user_id, user_client=user_client
        )
    return _respond(body.session_id, result)
