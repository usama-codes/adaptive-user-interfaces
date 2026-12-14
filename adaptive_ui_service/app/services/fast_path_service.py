# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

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
        *,
        agreement_top_k: int = 3,
        agreement_min_score: float = 0.5,
        direct_match_margin: float | None = None,
    ) -> None:
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("threshold must be between 0.0 and 1.0")
        if candidate_k < 1:
            raise ValueError("candidate_k must be at least 1")
        if agreement_top_k < 0:
            raise ValueError("agreement_top_k must not be negative")
        if not 0.0 <= agreement_min_score <= 1.0:
            raise ValueError("agreement_min_score must be between 0.0 and 1.0")
        if direct_match_margin is not None and not 0.0 <= direct_match_margin <= 1.0:
            raise ValueError("direct_match_margin must be between 0.0 and 1.0")

        self._retriever = retriever
        self._threshold = threshold
        self._candidate_k = candidate_k
        self._agreement_top_k = agreement_top_k
        self._agreement_min_score = agreement_min_score
        self._direct_match_margin = direct_match_margin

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
            agreement_top_k=settings.fast_path_agreement_top_k,
            agreement_min_score=settings.fast_path_agreement_min_score,
            direct_match_margin=(
                settings.fast_path_skip_llm_min_margin
                if settings.fast_path_skip_llm
                else None
            ),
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

    def direct_match(
        self,
        candidates: Sequence[retrieval_models.ScoredCapability],
    ) -> retrieval_models.ScoredCapability | None:
        """Return the top candidate when it is confident enough to skip the
        language model, or None. Disabled unless a direct-match margin is set.

        The top score must reach the threshold and lead the runner-up by the
        margin, so close pairs such as hide and show go to the model. Permissions
        are not checked here.
        """
        if self._direct_match_margin is None or not candidates:
            return None

        ranked = sorted(
            candidates,
            key=lambda candidate: candidate.score,
            reverse=True,
        )
        top = ranked[0]
        if top.score < self._threshold:
            return None
        if len(ranked) > 1 and top.score - ranked[1].score < self._direct_match_margin:
            return None
        return top

    def find_agreement(
        self,
        candidates: Sequence[retrieval_models.ScoredCapability],
        capability_id: str | None,
    ) -> retrieval_models.ScoredCapability | None:
        """Return the candidate the language model also chose, if retrieval ranks it
        among its top matches with at least the minimum score.

        Two independent signals naming the same capability are trusted even when
        the retrieval score alone is below the fast-path threshold. Permissions
        are not checked here.
        """
        if not isinstance(capability_id, str) or not capability_id.strip():
            return None

        ranked = sorted(
            candidates,
            key=lambda candidate: candidate.score,
            reverse=True,
        )[: self._agreement_top_k]
        for candidate in ranked:
            if (
                candidate.capability.capability_id == capability_id
                and candidate.score >= self._agreement_min_score
            ):
                return candidate
        return None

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
