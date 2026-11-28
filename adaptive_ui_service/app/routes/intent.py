import asyncio
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request, status
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from adaptive_ui_service.app.core import dependencies, exceptions
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import SessionStore, get_session_store
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services import normalization_service, permissions_service
from adaptive_ui_service.app.services import router as router_service
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.app.services.permissions_service import PermissionSet

router = APIRouter()

DEFAULT_DESTINATIONS = frozenset(
    {"sidebar", "secondary_panel", "project_overview", "work_packages"}
)


class IntentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    raw_text: str = Field(min_length=1, max_length=2000)
    project_id: int | None = Field(default=None, ge=1)


class IntentResponse(BaseModel):
    status: Literal["ok", "fallback", "rejected"]
    intent: dict[str, Any]
    capability: dict[str, Any] | None
    message: str


def _elapsed_ms(start_time: float) -> float:
    return round((time.perf_counter() - start_time) * 1000, 2)


def _build_user_context(capabilities: list[Capability]) -> dict[str, Any]:
    destinations = set(DEFAULT_DESTINATIONS)
    for capability in capabilities:
        target = capability.ui_change.get("target")
        if isinstance(target, str) and target.strip():
            destinations.add(target)

    return {
        "capabilities": [
            {"id": capability.capability_id, "name": capability.name}
            for capability in capabilities
        ],
        "destinations": sorted(destinations),
    }


async def _resolve_permissions(
    user_id: int,
    project_id: int | None,
    client: OpenProjectClient,
) -> PermissionSet:
    if project_id is not None:
        return await permissions_service.get_user_permissions(
            user_id, project_id, client
        )

    memberships = await permissions_service.get_user_memberships(user_id, client)
    if not memberships:
        return PermissionSet(user_id=user_id, project_id=0, permissions=[])

    membership = memberships[0]
    role_permissions_lists = await asyncio.gather(
        *[
            permissions_service.get_role_permissions(role_id, client)
            for role_id in membership.role_ids
        ]
    )

    seen: set[str] = set()
    permissions: list[str] = []
    for role_permissions in role_permissions_lists:
        for permission in role_permissions:
            if permission not in seen:
                seen.add(permission)
                permissions.append(permission)

    return PermissionSet(
        user_id=user_id,
        project_id=membership.project_id,
        permissions=permissions,
    )


@router.post(
    "/intent",
    status_code=status.HTTP_200_OK,
    response_model=IntentResponse,
)
async def receive_intent(
    body: IntentRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    openproject_client: OpenProjectClient = Depends(
        dependencies.get_openproject_client
    ),
    fast_path_service: FastPathService = Depends(dependencies.get_fast_path_service),
    capabilities: list[Capability] = Depends(dependencies.get_capabilities),
) -> IntentResponse:
    pipeline_start = time.perf_counter()

    session_start = time.perf_counter()
    session = session_store.get_session(body.session_id)
    if session is None:
        raise exceptions.SessionNotFoundError()
    session_store.update_last_accessed(body.session_id)
    request.state.session_id = body.session_id
    session_ms = _elapsed_ms(session_start)

    permissions_start = time.perf_counter()
    scoped_client = (
        OpenProjectClient(api_token=session.api_token)
        if session.api_token is not None
        else None
    )
    client = scoped_client or openproject_client
    resolved_project_id = (
        body.project_id if body.project_id is not None else session.project_id
    )
    try:
        permission_set = await _resolve_permissions(
            user_id=session.user_id,
            project_id=resolved_project_id,
            client=client,
        )
    finally:
        if scoped_client is not None:
            await scoped_client.close()
    permissions_ms = _elapsed_ms(permissions_start)

    normalize_start = time.perf_counter()
    user_context = _build_user_context(capabilities)
    intent = await normalization_service.normalize_intent(body.raw_text, user_context)
    normalize_ms = _elapsed_ms(normalize_start)

    route_start = time.perf_counter()
    decision = await run_in_threadpool(
        router_service.route,
        intent,
        permission_set,
        fast_path_service,
        query_text=body.raw_text,
    )
    route_ms = _elapsed_ms(route_start)

    logger.bind(
        session_id=body.session_id,
        user_id=session.user_id,
        project_id=permission_set.project_id,
        status=decision.status,
        session_ms=session_ms,
        permissions_ms=permissions_ms,
        normalize_ms=normalize_ms,
        route_ms=route_ms,
        total_ms=_elapsed_ms(pipeline_start),
    ).info("intent_pipeline_completed")

    return IntentResponse(
        status=decision.status,
        intent=decision.intent,
        capability=(
            decision.capability.model_dump(mode="json")
            if decision.capability is not None
            else None
        ),
        message=decision.message,
    )
