from fastapi import APIRouter, Depends, Header, status
from pydantic import BaseModel, ConfigDict, Field

from adaptive_ui_service.app.core import exceptions
from adaptive_ui_service.app.core.dependencies import get_openproject_client
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import SessionStore, get_session_store

router = APIRouter()


class SessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: int | None = Field(default=None, ge=1)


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
) -> SessionResponse:
    bearer_token = _extract_bearer_token(authorization)
    scoped_client = (
        OpenProjectClient(api_token=bearer_token) if bearer_token is not None else None
    )
    client = scoped_client or openproject_client

    try:
        user_payload = await client.get("/api/v3/users/me")
    finally:
        if scoped_client is not None:
            await scoped_client.close()

    user_id = user_payload.get("id") if isinstance(user_payload, dict) else None
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        raise exceptions.OpenProjectAPIError(
            status_code=502,
            response_body="",
            message="OpenProject user response missing valid id",
        )

    project_id = body.project_id if body is not None else None
    session = session_store.create_session(
        user_id=user_id,
        project_id=project_id,
        api_token=bearer_token,
    )
    return SessionResponse(session_id=session.session_id, user_id=session.user_id)
