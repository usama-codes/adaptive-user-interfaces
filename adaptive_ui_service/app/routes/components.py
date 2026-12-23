# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from typing import Any

from fastapi import APIRouter, Depends, Request
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from adaptive_ui_service.app.core import dependencies, exceptions
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import (
    SessionStore,
    get_session_store,
    require_session,
)
from adaptive_ui_service.app.routes.intent import IntentResponse
from adaptive_ui_service.app.services import diff_store_service, permissions_service
from adaptive_ui_service.app.services import router as router_service
from adaptive_ui_service.app.services.component_generation_service import (
    component_capability,
)
from adaptive_ui_service.app.services.component_library_service import ComponentLibrary
from adaptive_ui_service.app.services.permissions_service import PermissionSet

router = APIRouter(prefix="/components", tags=["components"])


class AcceptComponentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    proposal_id: str = Field(min_length=1)


@router.post("/accept", response_model=IntentResponse)
async def accept_component(
    body: AcceptComponentRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    openproject_client: OpenProjectClient = Depends(
        dependencies.get_openproject_client
    ),
    library: ComponentLibrary = Depends(dependencies.get_component_library),
    db: AsyncSession = Depends(dependencies.get_db_session),
) -> IntentResponse:
    """The user accepted a proposed component. The service kept its spec, so the
    client can't send another one; the gates run again before it is stored."""
    session = require_session(session_store, body.session_id)
    request.state.session_id = body.session_id
    proposal = session.proposals.get(body.proposal_id)
    if proposal is None:
        raise exceptions.ProposalNotFoundError()

    capability = component_capability(proposal.spec)
    change: dict[str, Any] = capability.ui_change
    project_id = diff_store_service.component_project_id(change, proposal.project_id)
    access = await permissions_service.resolve_project_access(
        session.user_id, proposal.project_id, openproject_client
    )
    decision = await run_in_threadpool(
        router_service.approve_component,
        router_service.component_intent(proposal.spec["page"], 1.0),
        capability,
        PermissionSet(user_id=session.user_id, project_id=project_id, permissions=[]),
        access,
        accepted=True,
    )

    version_id = None
    if decision.status == "ok":
        # Saved first: it can be repeated safely if storing the change conflicts.
        await library.save(
            db,
            user_id=session.user_id,
            request_text=proposal.request_text,
            page=proposal.current_page,
            spec=proposal.spec,
        )
        version = await diff_store_service.write_diff(
            db, user_id=session.user_id, project_id=project_id, payload=change
        )
        version_id = version.version_id
        session.proposals.pop(body.proposal_id, None)

    logger.bind(
        session_id=body.session_id,
        user_id=session.user_id,
        project_id=project_id,
        status=decision.status,
        version_id=str(version_id) if version_id is not None else None,
    ).info("component_accepted")

    return IntentResponse(
        status=decision.status,
        intent=decision.intent,
        capability=(
            decision.capability.model_dump(mode="json") if decision.capability else None
        ),
        message=decision.message,
        version_id=version_id,
        ui_change=decision.capability.ui_change if decision.capability else None,
    )
