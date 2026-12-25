# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal

from loguru import logger
from pydantic import BaseModel, ConfigDict

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.component_spec import PAGE_NAMES
from adaptive_ui_service.app.models.retrieval import FastPathStatus, ScoredCapability
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.app.services.governance_service import govern
from adaptive_ui_service.app.services.normalization_service import (
    CREATE_COMPONENT,
    FALLBACK_MESSAGE,
)
from adaptive_ui_service.app.services.option_catalogue import (
    COLUMN_ACTION,
    QUERY_ACTION,
    OptionCatalogue,
    OptionError,
)
from adaptive_ui_service.app.services.permissions_service import (
    PermissionSet,
    ProjectAccess,
)
from adaptive_ui_service.app.services.widget_support import (
    applies,
    not_applicable_message,
)

SLOW_PATH_PLACEHOLDER_MESSAGE = "slow path not available yet"
CLOSEST_SUGGESTION = (
    'I couldn\'t make that exact change. The closest I can do is "{name}"; '
    "ask for it if that is what you meant."
)
if TYPE_CHECKING:
    from adaptive_ui_service.app.services.component_generation_service import (
        GenerationOutcome,
    )

COMPONENT_PROPOSED = 'I can add "{title}", a {block} for {page}.'
COMPONENT_ADDED = 'Added "{title}", a {block} for {page}.'
# Below this retrieval score a suggestion is more likely to confuse than help.
SUGGESTION_MIN_SCORE = 0.6
# "compose": the request needs several changes, which only the slow path builds.
# "create_component": it asks for something new, which no capability provides.
NON_EXECUTABLE_ACTIONS = frozenset(
    {"clarify", "unsupported", "compose", "create_component"}
)

# Words that join several changes in one request. Such a request never skips
# the model, so one confident match cannot take only part of it.
_SEVERAL_CHANGES = re.compile(
    r"\b(and|then|plus|also|as well as)\b|[,;&+]|\b(mode|set ?up|layout|workspace)\b"
    # "grouped by month" is the chart's time scale, one change (T5.7).
    r"|\b(sorted|grouped|ordered|filtered) by\b(?! (the )?(days?|weeks?|months?)\b)",
    re.IGNORECASE,
)


# Asks for a new element ("add a card with ...", "I need a list of ..."). It may only
# keep a request from the shortcuts below: the model still decides what it is.
_NEW_COMPONENT = re.compile(
    r"\b(add|create|build|make|put|design|give me|i want|i need|i'?d like|get)\b"
    r"[^.?!]*?"
    r"\b(a|an|another)\s+"
    r"(?:(?!(?:to|the|on|in|of|from|for|and|column|filter|widget)\b)[\w'-]+\s+){0,5}?"
    r"(card|list|table|chart|graph|board)\b(?!\s+(view|mode|widget|column))",
    re.IGNORECASE,
)


def asks_for_component(text: str) -> bool:
    return _NEW_COMPONENT.search(text) is not None


def names_several_changes(text: str) -> bool:
    return _SEVERAL_CHANGES.search(text) is not None


def is_component_request(intent: dict, maybe_component: bool) -> bool:
    """Whether to generate a component. The model reads some requests for one element
    as "compose" or "unsupported"; generation still turns away what is not one."""
    action = intent.get("action")
    return action == CREATE_COMPONENT or (
        maybe_component and action in {"compose", "unsupported"}
    )


class RouteDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    # "proposed": an approved component the user has not accepted yet (T6.2).
    status: Literal["ok", "proposed", "fallback", "rejected"]
    intent: dict
    capability: Capability | None = None
    message: str
    # False when the request was understood but cannot be applied, so the
    # slow path must not try to approximate it.
    slow_path_allowed: bool = True


def derive_query(intent: dict, query_text: str | None = None) -> str:
    if query_text is not None and query_text.strip():
        return query_text.strip()

    parts = [
        str(value).replace("_", " ").strip()
        for value in (
            intent.get("action"),
            intent.get("target_capability_id"),
            intent.get("destination"),
        )
        if isinstance(value, str) and value.strip()
    ]
    return " ".join(parts)


def _intent_action(capability: Capability) -> str:
    action = str(capability.ui_change.get("action", ""))
    value = capability.ui_change.get("value")
    if action == "composite":
        return "compose"
    words = capability.capability_id.split("_")
    if value is False or action.startswith("hide"):
        return "hide"
    if value is not True and "hide" in words and "show" not in words:
        return "hide"
    if "move" in action:
        return "move"
    if "reorder" in action:
        return "reorder"
    return "show"


def intent_for_capability(capability: Capability, confidence: float) -> dict:
    """Build an intent for a capability chosen without normalization. It has
    the same shape as a normalized intent."""
    return {
        "action": _intent_action(capability),
        "target_capability_id": capability.capability_id,
        "destination": None,
        "confidence": round(min(max(float(confidence), 0.0), 1.0), 4),
        "clarification_question": None,
    }


def compose_intent(candidates: Sequence[ScoredCapability]) -> dict:
    """The intent of a request the slow path composes without normalization
    (T5.9). Its confidence is the best retrieval score."""
    return {
        "action": "compose",
        "target_capability_id": None,
        "destination": None,
        "confidence": round(max((c.score for c in candidates), default=0.0), 4),
        "clarification_question": None,
    }


def intent_for_match(candidate: ScoredCapability) -> dict:
    """Build the intent for a request matched by retrieval alone, without the
    language model."""
    return intent_for_capability(candidate.capability, candidate.score)


def wants_slow_path(decision: RouteDecision) -> bool:
    """A fallback the slow path may still handle: the fast path missed, or the
    request names something no capability covers. Requests that need a
    clarifying question are left alone."""
    return (
        decision.status == "fallback"
        and decision.slow_path_allowed
        and decision.intent.get("action") != "clarify"
    )


def route_proposal(
    intent: dict,
    proposal: Capability,
    permission_set: PermissionSet,
) -> RouteDecision:
    """Route a slow-path proposal through the same governance as a fast-path
    match. Nothing reaches `ok` without passing every gate."""
    verdict = govern(proposal, permission_set)
    if not verdict.approved:
        return _rejected(intent, verdict.message)
    if not applies(proposal):
        return _not_applicable(intent, proposal)
    return RouteDecision(
        status="ok",
        intent=intent_for_capability(proposal, intent.get("confidence", 0.0)),
        capability=proposal,
        message=proposal.name,
    )


def route_component(
    intent: dict,
    outcome: GenerationOutcome,
    permission_set: PermissionSet,
    access: ProjectAccess,
    *,
    accepted: bool = False,
) -> RouteDecision:
    """Turn a generation outcome into a reply. A spec goes through every governance
    gate again, so none reaches the widget without passing them."""
    if outcome.status == "rejected":
        return _rejected(intent, outcome.message)
    if outcome.capability is None:
        return RouteDecision(
            status="fallback",
            intent=intent,
            message=outcome.message or FALLBACK_MESSAGE,
            slow_path_allowed=False,
        )
    return approve_component(
        intent, outcome.capability, permission_set, access, accepted=accepted
    )


def component_intent(page: str, confidence: float) -> dict:
    """The intent of a component that needed no normalization."""
    return {
        "action": CREATE_COMPONENT,
        "target_capability_id": None,
        "destination": None,
        "confidence": round(min(max(confidence, 0.0), 1.0), 4),
        "clarification_question": None,
        "page": page,
    }


def approve_component(
    intent: dict,
    capability: Capability,
    permission_set: PermissionSet,
    access: ProjectAccess,
    *,
    accepted: bool,
) -> RouteDecision:
    """Check a component and offer it, or apply it once the user has accepted it."""
    verdict = govern(capability, permission_set, access)
    if not verdict.approved:
        return _rejected(intent, verdict.message)
    spec = capability.ui_change["value"]
    message = COMPONENT_ADDED if accepted else COMPONENT_PROPOSED
    return RouteDecision(
        status="ok" if accepted else "proposed",
        intent={**intent, "action": CREATE_COMPONENT, "page": spec["page"]},
        capability=capability,
        message=message.format(
            title=spec["title"], block=spec["block"], page=PAGE_NAMES[spec["page"]]
        ),
    )


def closest_suggestion(
    intent: dict, candidates: Sequence[ScoredCapability]
) -> RouteDecision | None:
    """A fallback that names the closest change the widget can apply, for a
    slow-path proposal that was refused. Nothing is stored; the user can ask
    for the named change. The model's own choice comes first when retrieval
    found it."""
    applicable = [
        candidate.capability
        for candidate in sorted(candidates, key=lambda c: c.score, reverse=True)
        if candidate.score >= SUGGESTION_MIN_SCORE and applies(candidate.capability)
    ]
    if not applicable:
        return None
    chosen = intent.get("target_capability_id")
    closest = next(
        (c for c in applicable if c.capability_id == chosen),
        applicable[0],
    )
    return RouteDecision(
        status="fallback",
        intent=intent,
        capability=None,
        message=CLOSEST_SUGGESTION.format(name=closest.name),
        slow_path_allowed=False,
    )


def needs_options(change: dict) -> bool:
    """Whether the change names filters, sorts, groupings or columns, which
    the option catalogue resolves."""
    if change.get("action") == "composite" and isinstance(change.get("value"), list):
        return any(
            isinstance(step, dict) and needs_options(step) for step in change["value"]
        )
    return change.get("action") in (QUERY_ACTION, COLUMN_ACTION)


def resolve_options(
    decision: RouteDecision, catalogue: OptionCatalogue
) -> RouteDecision:
    """An approved change with names turned into this instance's ids, or a
    fallback naming what the table does not have."""
    if decision.status != "ok" or decision.capability is None:
        return decision
    try:
        change = catalogue.resolve_change(decision.capability.ui_change)
    except OptionError as error:
        logger.bind(reason=str(error)).warning("option_rejected")
        return option_fallback(decision.intent, str(error))
    if change == decision.capability.ui_change:
        return decision
    return decision.model_copy(
        update={
            "capability": decision.capability.model_copy(update={"ui_change": change})
        }
    )


def option_fallback(intent: dict, message: str) -> RouteDecision:
    return RouteDecision(
        status="fallback",
        intent=intent,
        capability=None,
        message=message,
        slow_path_allowed=False,
    )


def _not_applicable(intent: dict, capability: Capability) -> RouteDecision:
    return RouteDecision(
        status="fallback",
        intent=intent,
        capability=None,
        message=not_applicable_message(capability),
        slow_path_allowed=False,
    )


def _rejected(intent: dict, message: str) -> RouteDecision:
    return RouteDecision(
        status="rejected",
        intent=intent,
        capability=None,
        message=message,
    )


def route(
    intent: dict,
    permission_set: PermissionSet,
    fast_path_service: FastPathService,
    *,
    query_text: str | None = None,
    candidates: Sequence[ScoredCapability] | None = None,
) -> RouteDecision:
    if intent.get("action") in NON_EXECUTABLE_ACTIONS:
        message = intent.get("clarification_question") or FALLBACK_MESSAGE
        return RouteDecision(
            status="fallback",
            intent=intent,
            capability=None,
            message=message,
        )

    if candidates is None:
        query = derive_query(intent, query_text=query_text)
        candidates = fast_path_service.retrieve_candidates(query)
    result = fast_path_service.decide_candidates(candidates, permission_set)

    # The model's choice wins when retrieval supports it, so it breaks ties
    # between close matches such as hide and show. Otherwise a confident
    # retrieval hit is used.
    matched: Capability | None = None
    agreed = fast_path_service.find_agreement(
        candidates, intent.get("target_capability_id")
    )
    if agreed is not None:
        matched = agreed.capability
    elif result.status == FastPathStatus.HIT and result.capability is not None:
        matched = result.capability

    if matched is not None:
        verdict = govern(matched, permission_set)
        if not verdict.approved:
            return _rejected(intent, verdict.message)
        # Permissions are checked first, so a viewer still hears that the
        # change is not theirs to make.
        if not applies(matched):
            return _not_applicable(intent, matched)
        return RouteDecision(
            status="ok",
            intent=intent,
            capability=matched,
            message=matched.name,
        )

    if result.status == FastPathStatus.PERMISSION_FILTERED:
        top_candidate = max(candidates, key=lambda candidate: candidate.score)
        verdict = govern(top_candidate.capability, permission_set)
        return _rejected(intent, verdict.message)

    return RouteDecision(
        status="fallback",
        intent=intent,
        capability=None,
        message=SLOW_PATH_PLACEHOLDER_MESSAGE,
    )
