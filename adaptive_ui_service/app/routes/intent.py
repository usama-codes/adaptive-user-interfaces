# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import asyncio
import time
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request, status
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from adaptive_ui_service.app.core import config, dependencies, exceptions
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import (
    ComponentProposal,
    SessionStore,
    get_session_store,
    require_session,
)
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.component_spec import PAGES
from adaptive_ui_service.app.models.retrieval import ScoredCapability
from adaptive_ui_service.app.services import (
    chart_values,
    component_generation_service,
    component_library_service,
    diff_store_service,
    governance_service,
    llm_providers,
    normalization_service,
    permissions_service,
)
from adaptive_ui_service.app.services import router as router_service
from adaptive_ui_service.app.services.component_library_service import ComponentLibrary
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.app.services.option_catalogue import (
    CatalogueService,
    OptionCatalogue,
)
from adaptive_ui_service.app.services.permissions_service import PermissionSet
from adaptive_ui_service.app.services.slow_path_service import SlowPathOutcome
from adaptive_ui_service.app.services.slow_path_service import run as run_slow_path
from adaptive_ui_service.app.services.slow_path_service import (
    synthesize as synthesize_slow_path,
)
from adaptive_ui_service.app.services.widget_placement import (
    destinations as widget_destinations,
)
from adaptive_ui_service.app.services.widget_placement import place as place_widget

router = APIRouter()

DEFAULT_DESTINATIONS = frozenset(
    {"sidebar", "secondary_panel", "project_overview", "work_packages"}
)


class IntentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    raw_text: str = Field(min_length=1, max_length=2000)
    project_id: int | None = Field(default=None, ge=1)
    page: Literal[PAGES] | None = None
    # A proposal the user is changing (T6.9): the request is read against its spec.
    revises: str | None = Field(default=None, min_length=1, max_length=64)


class IntentResponse(BaseModel):
    status: Literal["ok", "proposed", "fallback", "rejected"]
    intent: dict[str, Any]
    capability: dict[str, Any] | None
    message: str
    version_id: uuid.UUID | None = None
    ui_change: dict[str, Any] | None = None
    # Accepts a proposed component with POST /components/accept.
    proposal_id: str | None = None


REVISION_FAILED_MESSAGE = (
    "I couldn't change the component that way. Try saying what to change, "
    'such as "show it as a chart" or "only my tasks".'
)


def _elapsed_ms(start_time: float) -> float:
    return round((time.perf_counter() - start_time) * 1000, 2)


def _assistant_busy(
    body: IntentRequest, user_id: int, llm_usage: llm_providers.LlmUsage, stage: str
) -> IntentResponse:
    """Every language-model provider failed: say so and store nothing."""
    logger.bind(
        session_id=body.session_id,
        user_id=user_id,
        stage=stage,
        llm_providers=llm_usage.providers,
        llm_retries=llm_usage.retries,
    ).warning("intent_assistant_busy")
    return IntentResponse(
        status="fallback",
        intent=normalization_service.busy_intent(),
        capability=None,
        message=normalization_service.BUSY_MESSAGE,
    )


def _build_user_context(capabilities: list[Capability]) -> dict[str, Any]:
    destinations = (
        set(DEFAULT_DESTINATIONS)
        | set(widget_destinations())
        | set(chart_values.destinations())
    )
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
    catalogue_service: CatalogueService = Depends(dependencies.get_option_catalogue),
    library: ComponentLibrary = Depends(dependencies.get_component_library),
    db: AsyncSession = Depends(dependencies.get_db_session),
) -> IntentResponse:
    pipeline_start = time.perf_counter()
    settings = config.get_settings()
    llm_usage = llm_providers.start_request(settings)

    session_start = time.perf_counter()
    session = require_session(session_store, body.session_id)
    request.state.session_id = body.session_id
    session_ms = _elapsed_ms(session_start)
    revising = session.proposals.get(body.revises) if body.revises else None
    if body.revises and revising is None:
        raise exceptions.ProposalNotFoundError()

    resolved_project_id = (
        body.project_id if body.project_id is not None else session.project_id
    )
    # Read meanwhile, so a request that needs it seldom waits for it.
    catalogue_service.warm(openproject_client, resolved_project_id)
    catalogue_ms = 0.0

    async def load_catalogue() -> OptionCatalogue:
        nonlocal catalogue_ms
        catalogue_start = time.perf_counter()
        catalogue = await catalogue_service.get(openproject_client, resolved_project_id)
        catalogue_ms += _elapsed_ms(catalogue_start)
        return catalogue

    # Retrieval runs first: a confident match needs no language-model call.
    governance_start = time.perf_counter()
    candidates = await run_in_threadpool(
        fast_path_service.retrieve_candidates,
        body.raw_text,
    )
    project_scope = {resolved_project_id} if resolved_project_id is not None else None
    safe_candidates: list[ScoredCapability]
    safe_candidates, _first_rejection = await run_in_threadpool(
        governance_service.screen_candidates,
        candidates,
        project_scope,
    )
    # Normalization decides whether this is a new component, so it takes neither
    # shortcut: "a list of who is on this project and their roles" is one component.
    maybe_component = revising is not None or (
        settings.slow_path_enabled and router_service.asks_for_component(body.raw_text)
    )
    several_changes = revising is None and router_service.names_several_changes(
        body.raw_text
    )
    direct_match = (
        None
        if several_changes or maybe_component
        else fast_path_service.direct_match(safe_candidates)
    )
    governance_ms = _elapsed_ms(governance_start)

    permission_set = PermissionSet(
        user_id=session.user_id,
        project_id=resolved_project_id or 0,
        permissions=[],
    )
    permissions_ms = 0.0
    permissions_resolved = False

    async def resolve_permission_set() -> None:
        nonlocal permission_set, permissions_ms, permissions_resolved
        permissions_start = time.perf_counter()
        # The session token only proves identity. Non-admin users cannot
        # read their own memberships, so the service account looks them up.
        permission_set = await permissions_service.resolve_permissions(
            user_id=session.user_id,
            project_id=resolved_project_id,
            client=openproject_client,
        )
        permissions_ms = _elapsed_ms(permissions_start)
        permissions_resolved = True

    slow_path_ms = 0.0
    slow_path_used = False
    # Kept so the slow path never runs twice for one request.
    slow_path_outcome: SlowPathOutcome | None = None
    slow_path_tried = False
    decision: router_service.RouteDecision | None = None

    # A component the user accepted before needs no language model (T6.3).
    library_start = time.perf_counter()
    hit = (
        None
        if revising is not None
        else await library.find(
            db,
            user_id=session.user_id,
            request_text=body.raw_text,
            page=body.page,
            project_id=resolved_project_id,
        )
    )
    if hit is not None and (direct_match is None or hit.score >= direct_match.score):
        access, catalogue = await asyncio.gather(
            permissions_service.resolve_project_access(
                session.user_id, resolved_project_id, openproject_client
            ),
            load_catalogue(),
        )
        reused = component_library_service.reapply(hit.spec, catalogue, access)
        if reused is not None:
            decision = await run_in_threadpool(
                router_service.route_component,
                router_service.component_intent(hit.spec["page"], hit.score),
                reused,
                permission_set,
                access,
                accepted=True,
            )
    library_hit = decision is not None
    library_ms = _elapsed_ms(library_start)

    # A request that names several changes is composed by the slow path at once
    # (T5.9): normalization would only answer "compose", which costs a model
    # call. Permissions are read meanwhile. If the slow path proposes nothing,
    # the request takes the usual route below.
    if (
        decision is None
        and settings.slow_path_enabled
        and several_changes
        and not maybe_component
        and safe_candidates
    ):
        slow_path_used = slow_path_tried = True
        slow_path_start = time.perf_counter()
        permissions_task = asyncio.create_task(resolve_permission_set())
        try:
            slow_path_outcome = await run_slow_path(
                body.raw_text,
                capabilities,
                candidates,
                settings,
                several_changes=True,
                catalogue=await load_catalogue(),
            )
        except llm_providers.LlmUnavailableError:
            # No model answers: a confident retrieval match is still one of
            # the changes asked for.
            direct_match = fast_path_service.direct_match(safe_candidates)
        finally:
            await permissions_task
        slow_path_ms = _elapsed_ms(slow_path_start)
        if slow_path_outcome is not None and slow_path_outcome.proposal is not None:
            decision = await run_in_threadpool(
                router_service.route_proposal,
                router_service.compose_intent(safe_candidates),
                slow_path_outcome.proposal,
                permission_set,
            )

    normalize_ms = 0.0
    if decision is not None:
        intent = decision.intent
    elif revising is not None:
        intent = router_service.component_intent(revising.spec["page"], 1.0)
    elif direct_match is not None:
        intent = router_service.intent_for_match(direct_match)
    else:
        normalize_start = time.perf_counter()
        user_context = _build_user_context(capabilities)
        try:
            intent = await normalization_service.normalize_intent(
                body.raw_text, user_context, body.page
            )
        except llm_providers.LlmUnavailableError:
            return _assistant_busy(body, session.user_id, llm_usage, "normalization")
        normalize_ms = _elapsed_ms(normalize_start)

    generation_ms = 0.0
    if (
        decision is None
        and settings.slow_path_enabled
        and router_service.is_component_request(intent, maybe_component)
    ):
        generation_start = time.perf_counter()
        access, catalogue = await asyncio.gather(
            permissions_service.resolve_project_access(
                session.user_id, resolved_project_id, openproject_client
            ),
            load_catalogue(),
        )
        try:
            outcome = await component_generation_service.generate(
                body.raw_text,
                page=intent.get("page"),
                current_page=revising.current_page if revising else body.page,
                catalogue=catalogue,
                access=access,
                settings=settings,
                current_spec=revising.spec if revising else None,
                requested_actions=intent.get("actions", ()),
            )
        except llm_providers.LlmUnavailableError:
            return _assistant_busy(body, session.user_id, llm_usage, "generation")
        if outcome.status != "not_a_component":
            decision = await run_in_threadpool(
                router_service.route_component, intent, outcome, permission_set, access
            )
        generation_ms = _elapsed_ms(generation_start)

    if revising is not None and decision is None:
        decision = router_service.RouteDecision(
            status="fallback",
            intent=intent,
            message=REVISION_FAILED_MESSAGE,
            slow_path_allowed=False,
        )

    route_ms = 0.0
    executable = intent.get("action") not in router_service.NON_EXECUTABLE_ACTIONS

    if decision is None and executable and candidates and not safe_candidates:
        # The top candidate fails gate 1 or 2, so govern() never reaches the
        # permission gate and the empty permission set is not evaluated.
        verdict = await run_in_threadpool(
            governance_service.govern,
            candidates[0].capability,
            permission_set,
        )
        decision = router_service.RouteDecision(
            status="rejected",
            intent=intent,
            capability=None,
            message=verdict.message,
        )

    if decision is None:
        if executable and safe_candidates and not permissions_resolved:
            await resolve_permission_set()

        route_start = time.perf_counter()
        decision = await run_in_threadpool(
            router_service.route,
            intent,
            permission_set,
            fast_path_service,
            query_text=body.raw_text,
            candidates=safe_candidates,
        )
        route_ms = _elapsed_ms(route_start)

    # Slow path: adapt an existing capability when the fast path missed. Its
    # proposal goes through the same governance gates before anything is stored.
    # The model often picks one change for a request that names several ("focus
    # mode for my overdue tasks"), so such a request may still become a
    # composite; any other proposal keeps the single change.
    if (
        settings.slow_path_enabled
        and not slow_path_tried
        and not library_hit
        and several_changes
        and decision.status == "ok"
        and decision.capability is not None
        and decision.capability.ui_change.get("action") != "composite"
    ):
        slow_path_used = True
        slow_path_start = time.perf_counter()
        try:
            proposal = await synthesize_slow_path(
                body.raw_text,
                capabilities,
                candidates,
                settings,
                several_changes=True,
                catalogue=await load_catalogue(),
            )
        except llm_providers.LlmUnavailableError:
            # The single change the fast path found still stands.
            proposal = None
        if proposal is not None and proposal.ui_change.get("action") == "composite":
            decision = await run_in_threadpool(
                router_service.route_proposal, intent, proposal, permission_set
            )
        slow_path_ms += _elapsed_ms(slow_path_start)
    elif settings.slow_path_enabled and router_service.wants_slow_path(decision):
        slow_path_used = True
        slow_path_start = time.perf_counter()
        if slow_path_outcome is None:
            try:
                slow_path_outcome = await run_slow_path(
                    body.raw_text,
                    capabilities,
                    candidates,
                    settings,
                    several_changes,
                    catalogue=await load_catalogue(),
                )
            except llm_providers.LlmUnavailableError:
                return _assistant_busy(body, session.user_id, llm_usage, "slow_path")
        proposal = slow_path_outcome.proposal
        if proposal is None and slow_path_outcome.option_error is not None:
            decision = router_service.option_fallback(
                intent, slow_path_outcome.option_error
            )
        elif proposal is None:
            suggestion = (
                router_service.closest_suggestion(intent, safe_candidates)
                if slow_path_outcome.refused
                else None
            )
            decision = suggestion or router_service.RouteDecision(
                status="fallback",
                intent=intent,
                capability=None,
                message=normalization_service.FALLBACK_MESSAGE,
            )
        else:
            if not permissions_resolved:
                await resolve_permission_set()
            decision = await run_in_threadpool(
                router_service.route_proposal,
                intent,
                proposal,
                permission_set,
            )
        slow_path_ms += _elapsed_ms(slow_path_start)
    decision = place_widget(decision, body.raw_text, capabilities)
    decision = chart_values.fill(decision, body.raw_text)
    if (
        decision.status == "ok"
        and decision.capability is not None
        and router_service.needs_options(decision.capability.ui_change)
    ):
        decision = router_service.resolve_options(decision, await load_catalogue())

    # Only an approved change is stored; fallback and rejected stay side-effect free.
    store_ms = 0.0
    version_id: uuid.UUID | None = None
    if decision.status == "ok" and decision.capability is not None:
        project_id = permission_set.project_id
        if library_hit:
            project_id = diff_store_service.component_project_id(
                decision.capability.ui_change, resolved_project_id
            )
        elif project_id <= 0:
            raise exceptions.ProjectRequiredError()
        store_start = time.perf_counter()
        version = await diff_store_service.write_diff(
            db,
            user_id=session.user_id,
            project_id=project_id,
            payload=decision.capability.ui_change,
        )
        version_id = version.version_id
        store_ms = _elapsed_ms(store_start)

    proposal_id: str | None = None
    if decision.status == "proposed" and decision.capability is not None:
        proposal_id = session.add_proposal(
            ComponentProposal(
                request_text=revising.request_text if revising else body.raw_text,
                spec=decision.capability.ui_change["value"],
                project_id=resolved_project_id,
                current_page=revising.current_page if revising else body.page,
            )
        )

    logger.bind(
        session_id=body.session_id,
        user_id=session.user_id,
        project_id=resolved_project_id or permission_set.project_id,
        status=decision.status,
        llm_skipped=direct_match is not None or library_hit,
        library_hit=library_hit,
        slow_path_used=slow_path_used,
        llm_providers=llm_usage.providers,
        llm_retries=llm_usage.retries,
        session_ms=session_ms,
        normalize_ms=normalize_ms,
        governance_ms=governance_ms,
        permissions_ms=permissions_ms,
        route_ms=route_ms,
        slow_path_ms=slow_path_ms,
        generation_ms=generation_ms,
        library_ms=library_ms,
        catalogue_ms=catalogue_ms,
        store_ms=store_ms,
        version_id=str(version_id) if version_id is not None else None,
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
        version_id=version_id,
        ui_change=(
            decision.capability.ui_change if decision.capability is not None else None
        ),
        proposal_id=proposal_id,
    )
