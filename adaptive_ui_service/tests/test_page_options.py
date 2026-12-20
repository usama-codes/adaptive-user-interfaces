# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Options for the calendar, boards and My Page (T7.3)."""

import asyncio
import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.services import option_catalogue
from adaptive_ui_service.app.services.governance_service import run_governance_gates
from adaptive_ui_service.app.services.option_catalogue import (
    CALENDAR_VIEWS,
    MY_PAGE_WIDGET_NAMES,
    QUERY_TARGETS,
    OptionError,
)
from adaptive_ui_service.app.services.widget_support import WIDGET_ACTIONS

ROOT = Path(__file__).parents[2]
SCHEMA = json.loads(
    (ROOT / "adaptive_ui_service" / "schemas" / "diff.json").read_text(encoding="utf-8")
)
WIDGET_JS = (ROOT / "widget" / "adaptive-intent-widget.js").read_text(encoding="utf-8")
CALENDAR_COMPONENT = (
    ROOT / "frontend/src/app/features/calendar/wp-calendar/wp-calendar.component.ts"
)
SNAPSHOT = option_catalogue.load_snapshot()

GRID_FORM = {
    "_embedded": {
        "schema": {
            "widgets": {
                "_embedded": {
                    "allowedValues": [
                        {"_type": "GridWidget", "identifier": "news", "options": {}},
                        {
                            "_type": "GridWidget",
                            "identifier": "time_entries_current_user",
                        },
                        {"_type": "GridWidget", "identifier": "team_planner_overview"},
                    ]
                }
            }
        }
    }
}


def _rule(action: str) -> dict:
    return next(
        rule
        for rule in SCHEMA["$defs"]["change"]["allOf"]
        if rule["if"]["properties"]["action"].get("const") == action
    )


def _query(target: str, value: dict) -> dict:
    return {"action": "set_query", "target": target, "value": value}


BUGS = {"filters": [{"field": "type", "operator": "=", "values": ["Bug"]}]}


# -- My Page ---------------------------------------------------------------


def test_my_page_widgets_are_read_from_the_grid_form() -> None:
    assert option_catalogue.parse_my_page_widgets(GRID_FORM) == {
        "news": "News",
        "time_entries_current_user": "My spent time",
        "team_planner_overview": "Team planner overview",
    }


def test_my_page_widgets_are_optional() -> None:
    class Failing:
        async def post(self, path: str, body: dict) -> dict:
            raise RuntimeError("down")

    assert asyncio.run(option_catalogue.fetch_my_page_widgets(Failing())) == {}


def test_a_new_my_page_widget_is_reported_as_drift() -> None:
    live = replace(
        SNAPSHOT,
        my_page_widgets={**SNAPSHOT.my_page_widgets, "team_planner_overview": "Team"},
    )

    assert option_catalogue.drift(SNAPSHOT, live) == [
        "My Page widget team_planner_overview (Team)"
    ]


def test_the_snapshot_keeps_my_page_widgets() -> None:
    raw = SNAPSHOT.to_json()

    assert option_catalogue.OptionCatalogue.from_json(raw) == SNAPSHOT
    assert set(SNAPSHOT.my_page_widgets) == set(MY_PAGE_WIDGET_NAMES)


def test_my_page_cannot_be_changed_yet() -> None:
    """My Page has no project, and changes are stored per project. When this
    fails, a My Page action exists: cover every widget in the snapshot."""
    assert not any("my_page" in action for action in WIDGET_ACTIONS)


# -- calendar and boards: schema ---------------------------------------------


def test_the_schema_widget_and_service_agree_on_query_targets() -> None:
    schema = _rule("set_query")["then"]["properties"]["target"]["enum"]
    widget = re.search(r"const QUERY_PAGES = \{(.*?)\n  \};", WIDGET_JS, re.S)
    widget_targets = re.findall(r"^\s+(\w+): \{", widget.group(1), re.M)

    assert schema == list(QUERY_TARGETS) == widget_targets


def test_the_calendar_views_match_the_calendar_toolbar() -> None:
    schema = _rule("set_calendar_view")["then"]["properties"]["value"]["enum"]
    widget = dict(
        re.findall(
            r"(\w+): \"(\w+)\"",
            re.search(r"const CALENDAR_VIEWS = \{(.*?)\};", WIDGET_JS).group(1),
        )
    )

    assert schema == list(CALENDAR_VIEWS)
    assert widget == CALENDAR_VIEWS
    if CALENDAR_COMPONENT.exists():
        toolbar = re.search(r"right: '([^']*)'", CALENDAR_COMPONENT.read_text())
        assert toolbar.group(1).split(",") == list(CALENDAR_VIEWS.values())


@pytest.mark.parametrize("target", ["calendar", "board"])
def test_the_calendar_and_boards_take_filters(target: str) -> None:
    schema_result, safety_result = run_governance_gates(_query(target, BUGS))

    assert schema_result.passed is True, schema_result.reason
    assert safety_result.passed is True


@pytest.mark.parametrize("target", ["calendar", "board"])
@pytest.mark.parametrize(
    "value",
    [{"sort_by": {"field": "id", "direction": "asc"}}, {"group_by": "status"}],
)
def test_the_calendar_and_boards_take_nothing_but_filters(
    target: str, value: dict
) -> None:
    schema_result, _ = run_governance_gates(_query(target, value))

    assert schema_result.passed is False


def test_an_unknown_query_target_fails() -> None:
    assert run_governance_gates(_query("gantt", BUGS))[0].passed is False


@pytest.mark.parametrize("view", ["month", "week"])
def test_calendar_views_pass_the_gates(view: str) -> None:
    change = {"action": "set_calendar_view", "target": "calendar", "value": view}

    assert all(result.passed for result in run_governance_gates(change))


@pytest.mark.parametrize(
    "change",
    [
        {"action": "set_calendar_view", "target": "calendar", "value": "year"},
        {"action": "set_calendar_view", "target": "calendar"},
        {"action": "set_calendar_view", "target": "board", "value": "week"},
    ],
)
def test_other_calendar_views_fail(change: dict) -> None:
    assert run_governance_gates(change)[0].passed is False


# -- calendar and boards: option gate -----------------------------------------


@pytest.mark.parametrize("target", ["calendar", "board"])
def test_calendar_and_board_filters_resolve_like_the_tables(target: str) -> None:
    resolved = SNAPSHOT.resolve_change(_query(target, BUGS))
    bug = next(v.id for v in SNAPSHOT.filters["type"].values if v.name == "Bug")

    assert resolved == _query(
        target, {"filters": [{"field": "type", "operator": "=", "values": [bug]}]}
    )


def test_a_filter_the_instance_lacks_is_refused_on_the_board_too() -> None:
    with pytest.raises(OptionError, match="filtered by"):
        SNAPSHOT.resolve_change(
            _query(
                "board", {"filters": [{"field": "mood", "operator": "=", "values": []}]}
            )
        )


def test_sorting_the_calendar_is_refused_with_a_reason() -> None:
    with pytest.raises(OptionError, match="calendar can only be filtered"):
        SNAPSHOT.resolve_change(
            _query("calendar", {"sort_by": {"field": "id", "direction": "asc"}})
        )


def test_an_unknown_calendar_view_is_refused_with_a_reason() -> None:
    with pytest.raises(OptionError, match="month or week"):
        SNAPSHOT.resolve_change(
            {"action": "set_calendar_view", "target": "calendar", "value": "day"}
        )


def test_the_slow_path_is_told_about_the_calendar_and_boards() -> None:
    summary = SNAPSHOT.prompt_summary()

    assert summary["query_targets"]["calendar"] == "filters only"
    assert summary["calendar_views"] == list(CALENDAR_VIEWS)


# -- fast path -----------------------------------------------------------------


def test_every_type_and_calendar_view_has_calendar_and_board_entries() -> None:
    manifest = load_manifest()
    filtered = {
        (c.ui_change["target"], item["field"], tuple(item["values"]))
        for c in manifest
        if c.ui_change.get("action") == "set_query"
        for item in SNAPSHOT.resolve_change(c.ui_change)["value"].get("filters", [])
    }
    views = {
        c.ui_change["value"]
        for c in manifest
        if c.ui_change.get("action") == "set_calendar_view"
    }

    for target in ("calendar", "board"):
        for option in SNAPSHOT.filters["type"].values:
            assert (target, "type", (option.id,)) in filtered, f"{target} {option.name}"
        assert (target, "assignee", ("me",)) in filtered
    assert views == set(CALENDAR_VIEWS)


def test_calendar_and_board_entries_need_the_module_permission() -> None:
    needs = {"calendar": "view_calendar", "board": "show_board_views"}
    for capability in load_manifest():
        target = capability.ui_change.get("target")
        if target in needs:
            assert (
                needs[target] in capability.required_permissions
            ), capability.capability_id
