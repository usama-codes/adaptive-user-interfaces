# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import pytest

from scripts.benchmark_pipeline import case_kind, classify, path_taken, summarize


def _case(expected: str | None = "column_hide_assignee", **extra: str) -> dict:
    return {"id": "C-1", "expected_capability_id": expected, **extra}


def _response(status: str, capability_id: str | None = None) -> dict:
    capability = {"capability_id": capability_id} if capability_id else None
    return {"status": status, "capability": capability}


@pytest.mark.parametrize(
    ("case", "kind"),
    [
        (_case(), "positive"),
        (_case(None), "out_of_scope"),
        (_case(expected_outcome="permission_filtered"), "restricted"),
        (_case("time_chart_group_by_week"), "not_applicable"),
        (
            _case("member_widget_manage", expected_outcome="permission_filtered"),
            "restricted",
        ),
    ],
)
def test_case_kind(case: dict, kind: str) -> None:
    assert case_kind(case) == kind


@pytest.mark.parametrize(
    ("response", "bucket"),
    [
        (_response("ok", "column_hide_assignee"), "correct"),
        (_response("ok", "synthesized_column_hide_assignee_type"), "adapted"),
        (_response("ok", "column_hide_status"), "wrong_change"),
        (_response("fallback"), "missed"),
        (_response("rejected"), "missed"),
        (None, "error"),
    ],
)
def test_classify_positive_case(response: dict | None, bucket: str) -> None:
    assert classify(_case(), response) == bucket


@pytest.mark.parametrize(
    ("response", "bucket"),
    [
        (_response("fallback"), "correct"),
        (_response("rejected"), "correct"),
        (_response("ok", "column_hide_status"), "wrong_change"),
    ],
)
def test_classify_out_of_scope_case(response: dict, bucket: str) -> None:
    assert classify(_case(None), response) == bucket


@pytest.mark.parametrize(
    ("response", "bucket"),
    [
        (_response("rejected"), "correct"),
        (_response("ok", "column_hide_assignee"), "permission_violation"),
        (_response("ok", "column_hide_status"), "wrong_change"),
        (_response("fallback"), "missed"),
    ],
)
def test_classify_restricted_case(response: dict, bucket: str) -> None:
    case = _case(expected_outcome="permission_filtered")

    assert classify(case, response) == bucket


@pytest.mark.parametrize(
    ("response", "bucket"),
    [
        (
            {
                "status": "fallback",
                "capability": None,
                "message": 'I recognized "Group the work-over-time chart by week", '
                "but I can't make that kind of change yet.",
            },
            "correct",
        ),
        ({**_response("fallback"), "message": "I couldn't understand that."}, "missed"),
        (_response("ok", "time_chart_group_by_week"), "wrong_change"),
    ],
)
def test_classify_not_applicable_case(response: dict, bucket: str) -> None:
    assert classify(_case("time_chart_group_by_week"), response) == bucket


@pytest.mark.parametrize(
    ("log", "path"),
    [
        ({"llm_skipped": True, "slow_path_used": False}, "fast_path_direct"),
        ({"llm_skipped": False, "slow_path_used": True}, "slow_path"),
        ({"llm_skipped": False, "slow_path_used": False}, "fast_path_llm"),
        (None, "unknown"),
    ],
)
def test_path_taken(log: dict | None, path: str) -> None:
    assert path_taken(log) == path


def test_summarize_counts_accuracy_and_violations() -> None:
    def record(bucket: str, kind: str, path: str, ms: float) -> dict:
        log = {"total_ms": ms - 1}
        return {
            "bucket": bucket,
            "kind": kind,
            "path": path,
            "client_ms": ms,
            "log": log,
        }

    records = [
        record("correct", "positive", "fast_path_direct", 100),
        record("correct", "restricted", "fast_path_direct", 80),
        record("permission_violation", "restricted", "fast_path_llm", 900),
        record("missed", "positive", "slow_path", 2000),
    ]

    summary = summarize(records)

    assert summary["accuracy"] == {"numerator": 2, "denominator": 4, "value": 0.5}
    assert summary["permission_violations"] == 1
    assert summary["by_kind"]["restricted"] == {"correct": 1, "permission_violation": 1}
    assert summary["paths"] == {
        "fast_path_direct": 2,
        "fast_path_llm": 1,
        "slow_path": 1,
    }
    assert summary["latency_ms"]["max_ms"] == 2000
    assert summary["mean_stage_ms"] == {"total_ms": 769.0}
