from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.models import retrieval as retrieval_models
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services.permissions_service import PermissionSet


class Retriever(Protocol):
    def retrieve(
        self, query: str, k: int = 5
    ) -> list[retrieval_models.ScoredCapability]: ...


def is_permitted(
    capability: Capability,
    granted_permissions: frozenset[str],
) -> bool:
    return frozenset(capability.required_permissions) <= granted_permissions


class FastPathService:
    def __init__(
        self,
        retriever: Retriever,
        threshold: float,
        candidate_k: int,
    ) -> None:
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("threshold must be between 0.0 and 1.0")
        if candidate_k < 1:
            raise ValueError("candidate_k must be at least 1")

        self._retriever = retriever
        self._threshold = threshold
        self._candidate_k = candidate_k

    @classmethod
    def from_settings(
        cls,
        retriever: Retriever,
        settings: Settings,
    ) -> FastPathService:
        return cls(
            retriever=retriever,
            threshold=settings.fast_path_threshold,
            candidate_k=settings.fast_path_candidate_k,
        )

    def retrieve_candidates(
        self,
        intent: str,
    ) -> list[retrieval_models.ScoredCapability]:
        """Retrieve and rank candidates without performing permission checks."""
        query = intent.strip()
        if not query:
            return []

        candidates = self._retriever.retrieve(query, k=self._candidate_k)
        return sorted(
            candidates,
            key=lambda candidate: candidate.score,
            reverse=True,
        )

    def fast_path_lookup(
        self,
        intent: str,
        permission_set: PermissionSet,
    ) -> retrieval_models.FastPathResult:
        candidates = self.retrieve_candidates(intent)
        return self.decide_candidates(candidates, permission_set)

    def decide_candidates(
        self,
        candidates: Sequence[retrieval_models.ScoredCapability],
        permission_set: PermissionSet,
        *,
        threshold: float | None = None,
    ) -> retrieval_models.FastPathResult:
        active_threshold = self._threshold if threshold is None else threshold
        if not 0.0 <= active_threshold <= 1.0:
            raise ValueError("threshold must be between 0.0 and 1.0")

        candidates = sorted(
            candidates,
            key=lambda candidate: candidate.score,
            reverse=True,
        )
        if not candidates:
            return retrieval_models.FastPathResult(
                status=retrieval_models.FastPathStatus.LOW_CONFIDENCE
            )

        granted_permissions = frozenset(permission_set.permissions)
        permitted = [
            candidate
            for candidate in candidates
            if is_permitted(candidate.capability, granted_permissions)
        ]
        if permitted and permitted[0].score >= active_threshold:
            match = permitted[0]
            return retrieval_models.FastPathResult(
                status=retrieval_models.FastPathStatus.HIT,
                capability=match.capability,
                score=float(match.score),
            )

        if candidates[0].score >= active_threshold:
            return retrieval_models.FastPathResult(
                status=retrieval_models.FastPathStatus.PERMISSION_FILTERED
            )

        if permitted:
            match = permitted[0]
            return retrieval_models.FastPathResult(
                status=retrieval_models.FastPathStatus.LOW_CONFIDENCE,
                capability=match.capability,
                score=float(match.score),
            )
        return retrieval_models.FastPathResult(
            status=retrieval_models.FastPathStatus.LOW_CONFIDENCE
        )
