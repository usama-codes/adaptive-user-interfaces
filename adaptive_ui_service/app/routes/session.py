# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from fastapi import APIRouter, Depends, Header, status
from pydantic import BaseModel, ConfigDict, Field

from adaptive_ui_service.app.core import config, exceptions, user_assertion
from adaptive_ui_service.app.core.dependencies import (
    get_openproject_client,
    get_option_catalogue,
)
from adaptive_ui_service.app.core.openproject_client import (
    OpenProjectClient,
    client_for_token,
)
from adaptive_ui_service.app.core.session import SessionStore, get_session_store
from adaptive_ui_service.app.services.option_catalogue import CatalogueService

router = APIRouter()


class SessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: int | None = Field(default=None, ge=1)
    # Signed user id from the OpenProject page; see core/user_assertion.py.
    user_assertion: str | None = Field(default=None, min_length=1, max_length=512)


class SessionResponse(BaseModel):
    session_id: str
    user_id: int


def _extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


@router.post(
    "/session",
    status_code=status.HTTP_201_CREATED,
    response_model=SessionResponse,
)
async def create_session(
    body: SessionCreateRequest | None = None,
    authorization: str | None = Header(default=None),
    session_store: SessionStore = Depends(get_session_store),
    openproject_client: OpenProjectClient = Depends(get_openproject_client),
    catalogue_service: CatalogueService = Depends(get_option_catalogue),
) -> SessionResponse:
    bearer_token = _extract_bearer_token(authorization)
    assertion = body.user_assertion if body is not None else None
    if bearer_token is None and assertion is not None:
        user_id = user_assertion.verify(
            assertion, config.get_settings().adaptive_ui_shared_secret
        )
    else:
        # Without a token or an assertion this is the service account's user,
        # which is only meant for local tools such as curl and the E2E tests.
        user_id = await _current_user_id(bearer_token, openproject_client)

    project_id = body.project_id if body is not None else None
    # A session starts on page load, well before the first request needs it.
    catalogue_service.warm(openproject_client, project_id)
    session = session_store.create_session(
        user_id=user_id,
        project_id=project_id,
        api_token=bearer_token,
    )
    return SessionResponse(session_id=session.session_id, user_id=session.user_id)


async def _current_user_id(
    bearer_token: str | None, openproject_client: OpenProjectClient
) -> int:
    async with client_for_token(bearer_token, openproject_client) as client:
        user_payload = await client.get("/api/v3/users/me")

    user_id = user_payload.get("id") if isinstance(user_payload, dict) else None
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        raise exceptions.OpenProjectAPIError(
            status_code=502,
            response_body="",
            message="OpenProject user response missing valid id",
        )
    return user_id
