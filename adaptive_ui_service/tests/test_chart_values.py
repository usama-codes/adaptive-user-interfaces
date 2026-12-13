# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import pytest

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services import chart_values
from adaptive_ui_service.app.services.router import RouteDecision

DATE_RANGE = Capability(
    capability_id="time_chart_set_date_range",
    name="Set the work-over-time chart date range",
    description="Limit the work-over-time chart to a period.",
    category="time_charts",
    required_permissions=["view_project", "view_work_packages"],
    ui_change={
        "action": "set_date_range",
        "target": "#time-chart-panel",
        "value": "last_30_days",
    },
)
BY_WEEK = Capability(
    capability_id="time_chart_group_by_week",
    name="Group the work-over-time chart by week",
    description="Display the work-over-time chart with weekly grouping.",
    category="time_charts",
    required_permissions=["view_project", "view_work_packages"],
    ui_change={
        "action": "set_grouping",
        "target": "#time-chart-panel",
        "value": "week",
    },
)


def _approved(capability: Capability, destination: str | None = None) -> RouteDecision:
    return RouteDecision(
        status="ok",
        intent={
            "action": "show",
            "target_capability_id": capability.capability_id,
            "destination": destination,
            "confidence": 0.9,
            "clarification_question": None,
        },
        capability=capability,
        message=capability.name,
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("show the last two weeks in the chart", "last_14_days"),
        ("work chart for the past fortnight", "last_14_days"),
        ("limit the chart to the last 7 days", "last_7_days"),
        ("the chart for last week", "last_7_days"),
        ("Show the work chart for the last month", "last_month"),
        ("the chart for the past month only", "last_30_days"),
        ("Limit the chart to the last 30 days", "last_30_days"),
        ("show the past three months", "last_90_days"),
        ("time chart for the last quarter", "last_quarter"),
        ("show this quarter in the time chart", "this_quarter"),
        ("the work chart for this month", "this_month"),
        ("the current year in the chart", "this_year"),
        ("chart for the next 30 days", "next_30_days"),
        ("show the coming month", "next_30_days"),
        (
            "chart from 2026-01-01 to 2026-02-15",
            {"from": "2026-01-01", "to": "2026-02-15"},
        ),
        ("show the chart for the last few weeks", None),
        ("only recent weeks in the timeline chart", None),
        ("show the last 3 weeks", None),
        ("the chart for last year", None),
        ("chart from 2026-03-01 to 2026-01-01", None),
        ("limit the chart", None),
    ],
)
def test_periods_are_read_from_the_request(text: str, expected) -> None:
    assert chart_values.parse_date_range(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("weekly work graph please", "week"),
        ("Group the work chart by week", "week"),
        ("Display the timeline grouped by month", "month"),
        ("show the time chart daily", "day"),
        ("Show the chart grouped by week instead of month", "week"),
        ("monthly rather than weekly", "month"),
        ("group by week and by month", None),
        ("show the last 7 days", None),
        ("this week in the chart", None),
    ],
)
def test_time_scales_are_read_from_the_request(text: str, expected) -> None:
    assert chart_values.parse_grouping(text) == expected


def test_the_requested_period_replaces_the_stored_default() -> None:
    decision = chart_values.fill(
        _approved(DATE_RANGE), "the chart for the past two weeks"
    )

    assert decision.capability.ui_change["value"] == "last_14_days"
    assert decision.capability.ui_change["action"] == "set_date_range"
    assert decision.capability.required_permissions == DATE_RANGE.required_permissions


def test_the_requested_scale_wins_over_the_matched_one() -> None:
    decision = chart_values.fill(_approved(BY_WEEK), "show the work chart monthly")

    assert decision.capability.ui_change["value"] == "month"


def test_the_models_destination_is_used_when_the_text_names_none() -> None:
    decision = chart_values.fill(
        _approved(DATE_RANGE, destination="this_quarter"), "limit the chart"
    )
    assert decision.capability.ui_change["value"] == "this_quarter"

    unchanged = chart_values.fill(_approved(DATE_RANGE, destination="sidebar"), "chart")
    assert unchanged.capability.ui_change["value"] == "last_30_days"


def test_a_request_without_a_period_keeps_the_default() -> None:
    decision = _approved(DATE_RANGE)

    assert chart_values.fill(decision, "limit the time chart") is decision


def test_composite_steps_are_filled() -> None:
    composite = Capability(
        capability_id="composite_recent_weekly",
        name="Recent work by week",
        description="Set the date range; group by week",
        category="composite",
        required_permissions=["view_project", "view_work_packages"],
        ui_change={
            "action": "composite",
            "target": "view",
            "value": [DATE_RANGE.ui_change, {**BY_WEEK.ui_change, "value": "month"}],
        },
    )

    decision = chart_values.fill(
        _approved(composite),
        "focus the chart on the last two weeks, grouped by week",
    )

    assert decision.capability.ui_change["value"] == [
        {**DATE_RANGE.ui_change, "value": "last_14_days"},
        BY_WEEK.ui_change,
    ]


@pytest.mark.parametrize("status", ["fallback", "rejected"])
def test_only_approved_changes_are_filled(status: str) -> None:
    decision = _approved(DATE_RANGE).model_copy(update={"status": status})

    assert chart_values.fill(decision, "the last two weeks") is decision


def test_other_changes_are_left_alone() -> None:
    hide = Capability(
        capability_id="column_hide_assignee",
        name="Hide the Assignee column",
        description="Hide the Assignee column.",
        category="column_visibility",
        required_permissions=["view_work_packages"],
        ui_change={"action": "set_column_visibility", "target": "assignedTo"},
    )
    decision = _approved(hide)

    assert (
        chart_values.fill(decision, "hide assignee for the last two weeks") is decision
    )


def test_every_preset_and_scale_passes_the_diff_schema() -> None:
    for value in chart_values.DATE_PRESETS:
        decision = chart_values.fill(_approved(DATE_RANGE, destination=value), "chart")
        assert decision.capability.ui_change["value"] in (value, "last_30_days")
        if value != "last_30_days":
            assert decision.capability.ui_change["value"] == value
    for value in chart_values.GROUPINGS:
        decision = chart_values.fill(_approved(BY_WEEK, destination=value), "chart")
        assert decision.capability.ui_change["value"] == value
