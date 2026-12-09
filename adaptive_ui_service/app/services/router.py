from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.retrieval import FastPathStatus, ScoredCapability
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.app.services.governance_service import govern
from adaptive_ui_service.app.services.normalization_service import FALLBACK_MESSAGE
from adaptive_ui_service.app.services.permissions_service import PermissionSet

SLOW_PATH_PLACEHOLDER_MESSAGE = "slow path not available yet"
NON_EXECUTABLE_ACTIONS = frozenset({"clarify", "unsupported"})


class RouteDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["ok", "fallback", "rejected"]
    intent: dict
    capability: Capability | None = None
    message: str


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


def intent_for_match(candidate: ScoredCapability) -> dict:
    """Build the intent for a request matched by retrieval alone, without the
    language model."""
    return intent_for_capability(candidate.capability, candidate.score)


def intent_for_several_changes() -> dict:
    """The intent for a request sent straight to the slow path because it asks
    for several changes; no single capability is its target."""
    return {
        "action": "unsupported",
        "target_capability_id": None,
        "destination": None,
        "confidence": 0.0,
        "clarification_question": None,
    }


def wants_slow_path(decision: RouteDecision) -> bool:
    """A fallback the slow path may still handle: the fast path missed, or the
    request names something no capability covers. Requests that need a
    clarifying question are left alone."""
    return decision.status == "fallback" and decision.intent.get("action") != "clarify"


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
    return RouteDecision(
        status="ok",
        intent=intent_for_capability(proposal, intent.get("confidence", 0.0)),
        capability=proposal,
        message=proposal.name,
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
