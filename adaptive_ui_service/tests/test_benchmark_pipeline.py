# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import pytest

from adaptive_ui_service.app.models.capability import load_manifest
from scripts.benchmark_pipeline import (
    COMPOSITE_CASES,
    case_kind,
    classify,
    load_composite_cases,
    path_taken,
    summarize,
)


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
        (_case("view_toggle_grouping_row"), "not_applicable"),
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
                "message": 'I recognized "Show or hide the work-package grouping row", '
                "but I can't make that kind of change yet.",
            },
            "correct",
        ),
        ({**_response("fallback"), "message": "I couldn't understand that."}, "missed"),
        (_response("ok", "view_toggle_grouping_row"), "wrong_change"),
    ],
)
def test_classify_not_applicable_case(response: dict, bucket: str) -> None:
    assert classify(_case("view_toggle_grouping_row"), response) == bucket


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


_MANIFEST = {c.capability_id: c.ui_change for c in load_manifest()}
MY_TASKS = _MANIFEST["query_filter_assigned_to_me"]
OVERDUE = _MANIFEST["query_filter_overdue"]
SORT_BY_DUE_DATE = _MANIFEST["query_sort_due_date"]
HIDE_AUTHOR = {"action": "set_column_visibility", "target": "author", "value": False}
FOCUS_CASE = {
    "id": "K-1",
    "required": ["query_filter_assigned_to_me", "query_filter_overdue"],
    "optional": ["query_sort_due_date"],
    "expected_capability_id": None,
}


def _composite_response(*steps: dict) -> dict:
    return {
        "status": "ok",
        "capability": {"capability_id": "composite_focus"},
        "ui_change": {"action": "composite", "target": "view", "value": list(steps)},
    }


@pytest.mark.parametrize(
    ("response", "bucket"),
    [
        (_composite_response(MY_TASKS, OVERDUE), "correct"),
        (_composite_response(OVERDUE, MY_TASKS, SORT_BY_DUE_DATE), "correct"),
        (_composite_response(MY_TASKS, OVERDUE, HIDE_AUTHOR), "partial"),
        ({"status": "ok", "capability": None, "ui_change": OVERDUE}, "partial"),
        (_composite_response(HIDE_AUTHOR, SORT_BY_DUE_DATE), "wrong_change"),
        (_response("fallback"), "missed"),
        (_response("rejected"), "missed"),
    ],
)
def test_classify_composite_case(response: dict, bucket: str) -> None:
    assert case_kind(FOCUS_CASE) == "composite"
    assert classify(FOCUS_CASE, response) == bucket


def test_a_move_step_counts_whatever_position_it_names() -> None:
    case = {
        "id": "K-8",
        "required": ["widget_move_project_description", "widget_hide_news"],
        "optional": [],
        "expected_capability_id": None,
    }
    move_to_top = {**_MANIFEST["widget_move_project_description"], "value": "top"}

    response = _composite_response(move_to_top, _MANIFEST["widget_hide_news"])

    assert classify(case, response) == "correct"


def test_a_composite_case_can_require_a_steps_value() -> None:
    case = {
        "id": "K-11",
        "required": ["time_chart_set_date_range", "time_chart_group_by_day"],
        "optional": [],
        "values": {"time_chart_set_date_range": "last_14_days"},
        "expected_capability_id": None,
    }
    by_day = _MANIFEST["time_chart_group_by_day"]
    two_weeks = {**_MANIFEST["time_chart_set_date_range"], "value": "last_14_days"}

    assert classify(case, _composite_response(two_weeks, by_day)) == "correct"
    default_range = _MANIFEST["time_chart_set_date_range"]
    assert classify(case, _composite_response(default_range, by_day)) == "partial"


def test_the_composite_corpus_only_uses_changes_the_widget_can_apply() -> None:
    cases = load_composite_cases(COMPOSITE_CASES)

    assert len(cases) == 12
    assert len({case["id"] for case in cases}) == 12


SIDEBAR_CASE = {
    "id": "C-019",
    "expected_capability_id": "widget_move_project_summary",
    "pipeline_expected": {"outcome": "explained", "message": "no sidebar"},
}
VAGUE_MOVE_CASE = {
    "id": "C-029",
    "expected_capability_id": "widget_move_project_summary",
    "pipeline_expected": {"outcome": "clarify"},
}


@pytest.mark.parametrize(
    ("case", "response", "bucket"),
    [
        (
            SIDEBAR_CASE,
            {
                **_response("fallback"),
                "message": "The project overview has no sidebar.",
            },
            "correct",
        ),
        (SIDEBAR_CASE, {**_response("fallback"), "message": "Try again."}, "missed"),
        (SIDEBAR_CASE, _response("ok", "widget_move_project_summary"), "wrong_change"),
        (
            VAGUE_MOVE_CASE,
            {**_response("fallback"), "message": "Where should it go?"},
            "correct",
        ),
        (
            VAGUE_MOVE_CASE,
            {**_response("fallback"), "message": "I can't do that."},
            "missed",
        ),
        (
            VAGUE_MOVE_CASE,
            _response("ok", "widget_move_project_summary"),
            "wrong_change",
        ),
    ],
)
def test_classify_explained_and_clarify_cases(
    case: dict, response: dict, bucket: str
) -> None:
    assert case_kind(case) == case["pipeline_expected"]["outcome"]
    assert classify(case, response) == bucket
