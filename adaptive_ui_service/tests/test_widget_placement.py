# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import pytest

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services import widget_placement
from adaptive_ui_service.app.services.router import RouteDecision


def _move(target: str) -> Capability:
    return Capability(
        capability_id=f"widget_move_{target}",
        name=f"Move the {target} widget",
        description=f"Move the {target} widget.",
        category="widget_placement",
        required_permissions=["view_project", "manage_dashboards"],
        ui_change={"action": "move_widget", "target": target},
    )


MOVES = [_move("members"), _move("news"), _move("project_summary")]


def _approved(capability: Capability, destination: str | None = None) -> RouteDecision:
    return RouteDecision(
        status="ok",
        intent={
            "action": "move",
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
        ("move the members widget to the bottom", ("members", "bottom")),
        ("put the news widget at the end of the overview", ("news", "bottom")),
        ("move the summary to the top", ("project_summary", "top")),
        ("put the project summary first", ("project_summary", "top")),
        ("move the news widget below the members widget", ("news", "after:members")),
        (
            "put members above the description",
            ("members", "before:project_description"),
        ),
        ("move the members widget under news", ("members", "after:news")),
        (
            "move budget by cost type after budget totals",
            ("budget_by_cost_type", "after:budget_totals"),
        ),
        ("move the members widget", ("members", None)),
        (
            "Move the work-package chart widget to another position",
            ("work_packages_graph", None),
        ),
    ],
)
def test_parse_reads_the_widget_and_its_position(text: str, expected: tuple) -> None:
    assert widget_placement.parse(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Move the project summary widget to the sidebar",
        "put the news in the side panel",
        "move members to the right column",
    ],
)
def test_parse_refuses_areas_the_overview_does_not_have(text: str) -> None:
    with pytest.raises(widget_placement.NoSuchArea):
        widget_placement.parse(text)


def test_every_position_matches_the_diff_schema() -> None:
    for position in widget_placement.destinations():
        assert widget_placement.POSITION_PATTERN.match(position)


def test_place_adds_the_position_to_the_move() -> None:
    decision = widget_placement.place(
        _approved(MOVES[0]), "move the members widget to the bottom", MOVES
    )

    assert decision.status == "ok"
    assert decision.capability.ui_change == {
        "action": "move_widget",
        "target": "members",
        "value": "bottom",
    }


def test_place_defaults_to_the_top() -> None:
    decision = widget_placement.place(
        _approved(MOVES[0]), "move the members widget", MOVES
    )

    assert decision.capability.ui_change["value"] == "top"


def test_place_uses_the_model_destination_when_the_text_names_none() -> None:
    decision = widget_placement.place(
        _approved(MOVES[0], destination="after:news"), "shift members around", MOVES
    )

    assert decision.capability.ui_change["value"] == "after:news"


def test_place_moves_the_widget_named_before_the_position() -> None:
    # Retrieval matched the members move, but the request moves news.
    decision = widget_placement.place(
        _approved(MOVES[0]), "move the news widget below the members widget", MOVES
    )

    assert decision.capability.capability_id == "widget_move_news"
    assert decision.capability.ui_change == {
        "action": "move_widget",
        "target": "news",
        "value": "after:members",
    }
    assert decision.intent["target_capability_id"] == "widget_move_news"


@pytest.mark.parametrize(
    ("text", "destination"),
    [
        ("Move the project summary widget to the sidebar", None),
        ("move the summary somewhere else", "sidebar"),
    ],
)
def test_place_explains_where_widgets_can_go(
    text: str, destination: str | None
) -> None:
    decision = widget_placement.place(_approved(MOVES[2], destination), text, MOVES)

    assert decision.status == "fallback"
    assert decision.capability is None
    assert decision.message == widget_placement.NO_SUCH_AREA_MESSAGE


def test_place_leaves_other_decisions_alone() -> None:
    rejected = RouteDecision(
        status="rejected", intent={}, capability=None, message="No permission."
    )
    hide = Capability(
        capability_id="column_hide_status",
        name="Hide the Status column",
        description="Hide it.",
        category="column_visibility",
        required_permissions=["view_work_packages"],
        ui_change={
            "action": "set_column_visibility",
            "target": "status",
            "value": False,
        },
    )

    assert widget_placement.place(rejected, "to the sidebar", MOVES) is rejected
    approved_hide = _approved(hide)
    assert (
        widget_placement.place(approved_hide, "to the sidebar", MOVES) is approved_hide
    )


@pytest.mark.parametrize(
    "text",
    ["put the summary somewhere else", "move the project summary elsewhere"],
)
def test_a_move_to_no_named_place_asks_where(text: str) -> None:
    summary = _move("project_summary")

    decision = widget_placement.place(_approved(summary), text, MOVES)

    assert decision.status == "fallback"
    assert decision.capability is None
    assert decision.intent["action"] == "clarify"
    assert decision.message.startswith("Where should the project_summary widget go?")
    assert decision.intent["clarification_question"] == decision.message
