from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.retrieval import FastPathStatus, ScoredCapability
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.app.services.normalization_service import FALLBACK_MESSAGE
from adaptive_ui_service.app.services.permissions_service import PermissionSet

SLOW_PATH_PLACEHOLDER_MESSAGE = "slow path not available yet"
PERMISSION_REJECTED_MESSAGE = "You do not have permission to perform this action."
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
        result = fast_path_service.fast_path_lookup(query, permission_set)
    else:
        result = fast_path_service.decide_candidates(candidates, permission_set)

    if result.status == FastPathStatus.HIT and result.capability is not None:
        return RouteDecision(
            status="ok",
            intent=intent,
            capability=result.capability,
            message=result.capability.name,
        )

    if result.status == FastPathStatus.PERMISSION_FILTERED:
        return RouteDecision(
            status="rejected",
            intent=intent,
            capability=None,
            message=PERMISSION_REJECTED_MESSAGE,
        )

    return RouteDecision(
        status="fallback",
        intent=intent,
        capability=None,
        message=SLOW_PATH_PLACEHOLDER_MESSAGE,
    )
