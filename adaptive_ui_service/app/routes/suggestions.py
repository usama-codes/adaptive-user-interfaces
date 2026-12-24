# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import asyncio
import uuid

from fastapi import APIRouter, Depends, Request, Response, status
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

import adaptive_ui_service.app.services.suggestion_metrics as suggestion_metrics
from adaptive_ui_service.app.core import config, dependencies, exceptions
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import (
    ComponentProposal,
    SessionStore,
    get_session_store,
    require_session,
)
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.routes.intent import IntentResponse
from adaptive_ui_service.app.services import (
    component_suggestion_service,
    diff_store_service,
    implicit_signals,
    llm_providers,
    permissions_service,
)
from adaptive_ui_service.app.services import router as router_service
from adaptive_ui_service.app.services.option_catalogue import CatalogueService
from adaptive_ui_service.app.services.permissions_service import PermissionSet

router = APIRouter(prefix="/suggestions", tags=["suggestions"])

NO_CAPABILITY_MESSAGE = "I can't make that change for you."


class AcceptSuggestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    project_id: int | None = Field(default=None, ge=1)
    signal: implicit_signals.Signal


class SuggestionEventRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    signal: implicit_signals.OfferedSignal
    outcome: suggestion_metrics.Outcome


class SuggestComponentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    project_id: int | None = Field(default=None, ge=1)
    signal: implicit_signals.ViewRepeatedSignal


@router.post("/events", status_code=status.HTTP_204_NO_CONTENT)
async def record_suggestion_event(
    body: SuggestionEventRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    capabilities: list[Capability] = Depends(dependencies.get_capabilities),
    db: AsyncSession = Depends(dependencies.get_db_session),
) -> Response:
    """Count what happened to a suggestion the widget offered. The signal is
    only used to find its capability; its column, field and values are not
    kept, and neither is the session or the user."""
    require_session(session_store, body.session_id)
    request.state.session_id = body.session_id
    capability = implicit_signals.capability_for(body.signal, capabilities)
    capability_id = capability.capability_id if capability else None

    await suggestion_metrics.record_event(
        db,
        signal_type=body.signal.type,
        capability_id=capability_id,
        outcome=body.outcome,
    )
    logger.bind(
        signal=body.signal.type, capability_id=capability_id, outcome=body.outcome
    ).info("suggestion_event_recorded")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/component", response_model=IntentResponse)
async def suggest_component(
    body: SuggestComponentRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    openproject_client: OpenProjectClient = Depends(
        dependencies.get_openproject_client
    ),
    catalogue_service: CatalogueService = Depends(dependencies.get_option_catalogue),
) -> IntentResponse:
    """Propose a component for a view the user keeps setting up (T7.2). Nothing is
    stored: the proposal is accepted through `POST /components/accept`."""
    session = require_session(session_store, body.session_id)
    request.state.session_id = body.session_id
    project_id = body.project_id if body.project_id is not None else session.project_id
    if project_id is None:
        raise exceptions.ProjectRequiredError()

    intent = router_service.component_intent(
        component_suggestion_service.PAGE, body.signal.confidence
    )
    settings = config.get_settings()
    outcome = component_suggestion_service.DROPPED
    access = None
    if settings.slow_path_enabled and not session.component_suggested:
        # Set before the model is asked, so two requests at once make one suggestion.
        session.component_suggested = True
        access, catalogue = await asyncio.gather(
            permissions_service.resolve_project_access(
                session.user_id, project_id, openproject_client
            ),
            catalogue_service.get(openproject_client, project_id),
        )
        try:
            outcome = await component_suggestion_service.suggest(
                body.signal, catalogue=catalogue, access=access, settings=settings
            )
        except llm_providers.LlmUnavailableError:
            session.component_suggested = False

    decision = await run_in_threadpool(
        router_service.route_component,
        intent,
        outcome,
        PermissionSet(user_id=session.user_id, project_id=project_id, permissions=[]),
        # Only read for a proposal, which has it.
        access,  # type: ignore[arg-type]
    )
    proposal_id = None
    if decision.status == "proposed" and decision.capability is not None:
        spec = decision.capability.ui_change["value"]
        proposal_id = session.add_proposal(
            # The title stands in for a request: asking for it later finds this one.
            ComponentProposal(
                request_text=spec["title"],
                spec=spec,
                project_id=project_id,
                current_page=component_suggestion_service.PAGE,
            )
        )

    logger.bind(
        session_id=body.session_id,
        user_id=session.user_id,
        project_id=project_id,
        channel="implicit",
        signal=body.signal.type,
        confidence=round(body.signal.confidence, 4),
        status=decision.status,
    ).info("component_suggested")

    return IntentResponse(
        status=decision.status,
        intent=decision.intent,
        capability=(
            decision.capability.model_dump(mode="json") if decision.capability else None
        ),
        message=decision.message,
        version_id=None,
        ui_change=decision.capability.ui_change if decision.capability else None,
        proposal_id=proposal_id,
    )


@router.post("/accept", response_model=IntentResponse)
async def accept_suggestion(
    body: AcceptSuggestionRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    openproject_client: OpenProjectClient = Depends(
        dependencies.get_openproject_client
    ),
    capabilities: list[Capability] = Depends(dependencies.get_capabilities),
    db: AsyncSession = Depends(dependencies.get_db_session),
) -> IntentResponse:
    """The user accepted a suggestion the widget offered. The change goes
    through the same gates as a chat request before it is stored."""
    session = require_session(session_store, body.session_id)
    request.state.session_id = body.session_id
    project_id = body.project_id if body.project_id is not None else session.project_id
    if project_id is None:
        raise exceptions.ProjectRequiredError()

    capability = implicit_signals.capability_for(body.signal, capabilities)
    intent = implicit_signals.intent_for(body.signal, capability)

    if capability is None:
        decision = router_service.RouteDecision(
            status="fallback", intent=intent, message=NO_CAPABILITY_MESSAGE
        )
    else:
        permission_set = await permissions_service.resolve_permissions(
            user_id=session.user_id,
            project_id=project_id,
            client=openproject_client,
        )
        decision = await run_in_threadpool(
            router_service.route_proposal, intent, capability, permission_set
        )

    version_id: uuid.UUID | None = None
    if decision.status == "ok" and decision.capability is not None:
        version = await diff_store_service.write_diff(
            db,
            user_id=session.user_id,
            project_id=project_id,
            payload=decision.capability.ui_change,
        )
        version_id = version.version_id

    logger.bind(
        session_id=body.session_id,
        user_id=session.user_id,
        project_id=project_id,
        channel="implicit",
        signal=body.signal.type,
        capability_id=capability.capability_id if capability else None,
        confidence=round(body.signal.confidence, 4),
        status=decision.status,
        version_id=str(version_id) if version_id is not None else None,
    ).info("implicit_suggestion_accepted")

    return IntentResponse(
        status=decision.status,
        intent=decision.intent,
        capability=(
            decision.capability.model_dump(mode="json")
            if decision.capability is not None
            else None
        ),
        message=decision.message,
        version_id=version_id,
        ui_change=(
            decision.capability.ui_change if decision.capability is not None else None
        ),
    )
