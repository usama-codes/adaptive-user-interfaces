# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""The changes the browser widget can apply.

The governance gates accept more actions than the widget applies: the manifest
still lists capabilities such as reordering overview sections, so retrieval
recognizes them, but storing one would only make the widget answer "I can't
apply that kind of change yet". Neither path stores a change outside this list.

The widget also checks each value (a selector it trusts, a calendar view it has),
which this list cannot. When it still cannot draw a stored change, it rolls that
version back, so a stored change is always one the user can see.
"""

from __future__ import annotations

from adaptive_ui_service.app.models.capability import Capability

# Keep in step with CHANGE_HANDLERS in widget/adaptive-intent-widget.js.
WIDGET_ACTIONS = frozenset(
    {
        "set_column_visibility",
        "toggle_visibility",
        "move_widget",
        "set_query",
        "select_view",
        "set_grouping",
        "set_date_range",
        "expand_all",
        "collapse_all",
        # Month or week in the calendar (T7.3).
        "set_calendar_view",
        # Several of the above, applied and undone together (T4.4).
        "composite",
        # Generated components placed in page slots (T6.8).
        "add_component",
        "remove_component",
    }
)

# The views select_view can open; VIEW_PATHS in the widget.
WIDGET_VIEWS = frozenset({"list", "gantt", "board", "calendar"})

CAN_DO = (
    "I can show or hide columns and overview widgets, move overview widgets, "
    "filter, sort or group the work packages, filter the calendar and boards, "
    "show the calendar by month or week, expand or collapse groups, switch "
    "views, and group the project timeline or set its date range."
)


def applies(capability: Capability) -> bool:
    return change_applies(capability.ui_change)


def change_applies(change: dict) -> bool:
    if change.get("action") == "composite":
        steps = change.get("value")
        return isinstance(steps, list) and all(
            isinstance(step, dict)
            and step.get("action") != "composite"
            and change_applies(step)
            for step in steps
        )
    return change.get("action") in WIDGET_ACTIONS


def not_applicable_message(capability: Capability) -> str:
    return (
        f'I recognized "{capability.name}", but I can\'t make that kind of change '
        f"yet. {CAN_DO}"
    )
