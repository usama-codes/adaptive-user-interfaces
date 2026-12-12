# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from collections import Counter
from pathlib import Path

from adaptive_ui_service.app.models.capability import Capability, load_manifest
from adaptive_ui_service.app.models.retrieval import FastPathStatus, ScoredCapability
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.app.services.permissions_service import PermissionSet
from scripts.benchmark_fast_path import aggregate_metrics, classify_result, load_cases

ROOT = Path(__file__).resolve().parents[2]


class EmptyRetriever:
    def retrieve(self, query: str, k: int = 5) -> list[ScoredCapability]:
        return []


def _capability(
    capability_id: str = "column_hide_assignee",
    required_permissions: list[str] | None = None,
) -> Capability:
    return Capability(
        capability_id=capability_id,
        name="Hide the Assignee column",
        description="Hide the Assignee column in the work-package list.",
        category="column_visibility",
        required_permissions=required_permissions or ["view_work_packages"],
        ui_change={"action": "set_column_visibility", "target": "assignedTo"},
    )


def _permissions(*permissions: str) -> PermissionSet:
    return PermissionSet(user_id=1, project_id=1, permissions=list(permissions))


def _case(
    expected_capability_id: str | None,
    *,
    expected_outcome: str | None = None,
) -> dict:
    return {
        "expected_capability_id": expected_capability_id,
        "expected_outcome": expected_outcome,
    }


def _decide(
    capability: Capability,
    score: float,
    permissions: PermissionSet,
    threshold: float = 0.80,
):
    service = FastPathService(EmptyRetriever(), threshold=threshold, candidate_k=10)
    ranked = [ScoredCapability(capability=capability, score=score)]
    return (
        service.decide_candidates(ranked, permissions, threshold=threshold),
        ranked,
    )


def test_correct_hit_is_scored_as_correct() -> None:
    capability = _capability()
    permissions = _permissions("view_work_packages")
    result, ranked = _decide(capability, 0.91, permissions)

    classification = classify_result(
        result,
        _case(capability.capability_id),
        ranked,
        permissions,
        0.80,
    )

    assert classification["bucket"] == "correct_hit"
    assert classification["expected_pass"] is True


def test_hit_for_another_capability_is_scored_as_wrong() -> None:
    permissions = _permissions("view_work_packages")
    result, ranked = _decide(_capability("column_hide_status"), 0.91, permissions)

    classification = classify_result(
        result,
        _case("column_hide_assignee"),
        ranked,
        permissions,
        0.80,
    )

    assert classification["bucket"] == "wrong_hit"
    assert classification["expected_pass"] is False


def test_hit_on_negative_case_is_scored_as_wrong() -> None:
    permissions = _permissions("view_work_packages")
    result, ranked = _decide(_capability(), 0.91, permissions)

    classification = classify_result(
        result,
        _case(None),
        ranked,
        permissions,
        0.80,
    )

    assert classification["bucket"] == "wrong_hit"
    assert classification["expected_pass"] is False


def test_below_threshold_candidate_is_scored_as_fallback() -> None:
    capability = _capability()
    permissions = _permissions("view_work_packages")
    result, ranked = _decide(capability, 0.62, permissions)

    classification = classify_result(
        result,
        _case(capability.capability_id),
        ranked,
        permissions,
        0.80,
    )

    assert result.status == FastPathStatus.LOW_CONFIDENCE
    assert classification["bucket"] == "fallback"


def test_correctly_blocked_permission_case_is_an_expected_pass() -> None:
    capability = _capability(
        "column_manage_custom_fields",
        ["view_work_packages", "manage_types"],
    )
    permissions = _permissions("view_work_packages")
    result, ranked = _decide(capability, 0.91, permissions)

    classification = classify_result(
        result,
        _case(
            capability.capability_id,
            expected_outcome="permission_filtered",
        ),
        ranked,
        permissions,
        0.80,
    )

    assert result.status == FastPathStatus.PERMISSION_FILTERED
    assert classification["bucket"] == "permission_filtered"
    assert classification["expected_pass"] is True


def test_score_equal_to_threshold_is_a_hit() -> None:
    capability = _capability()
    permissions = _permissions("view_work_packages")
    result, ranked = _decide(capability, 0.80, permissions)

    classification = classify_result(
        result,
        _case(capability.capability_id),
        ranked,
        permissions,
        0.80,
    )

    assert result.status == FastPathStatus.HIT
    assert classification["bucket"] == "correct_hit"


def test_decision_threshold_can_vary_without_retrieving_again() -> None:
    capability = _capability()
    permissions = _permissions("view_work_packages")
    ranked = [ScoredCapability(capability=capability, score=0.80)]
    retriever = EmptyRetriever()
    service = FastPathService(retriever, threshold=0.85, candidate_k=10)

    lower_threshold = service.decide_candidates(
        ranked,
        permissions,
        threshold=0.75,
    )
    configured_threshold = service.decide_candidates(ranked, permissions)

    assert lower_threshold.status == FastPathStatus.HIT
    assert configured_threshold.status == FastPathStatus.LOW_CONFIDENCE


def test_aggregate_rates_include_explicit_denominators() -> None:
    cases = [
        _case("column_hide_assignee"),
        _case(None),
    ]
    classifications = [
        {"bucket": "correct_hit", "expected_pass": True},
        {"bucket": "wrong_hit", "expected_pass": False},
    ]

    metrics = aggregate_metrics(classifications, cases)

    assert metrics["counts"]["correct_hit"] + metrics["counts"]["wrong_hit"] == 2
    assert metrics["rates"]["correct_hit_rate"] == {
        "numerator": 1,
        "denominator": 1,
        "value": 1.0,
    }
    assert metrics["rates"]["wrong_hit_rate"] == {
        "numerator": 1,
        "denominator": 2,
        "value": 0.5,
    }


def test_evaluation_corpus_has_60_labeled_cases_and_authored_baseline() -> None:
    capabilities = load_manifest()
    profiles, cases = load_cases(
        ROOT / "adaptive_ui_service" / "tests" / "data" / "fast_path_eval_cases.json",
        {capability.capability_id for capability in capabilities},
    )

    assert len(profiles) == 7
    assert len(cases) == 60
    assert sum(case["origin"] == "authored_baseline_18" for case in cases) == 18
    assert Counter(case["category"] for case in cases) == {
        "direct_paraphrase": 22,
        "colloquial_noisy": 8,
        "near_boundary": 8,
        "out_of_scope": 12,
        "permission_restricted": 10,
    }
