# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""The changes the browser widget can apply.

The governance gates accept more actions than the widget applies: the manifest
still lists capabilities such as chart grouping, so retrieval recognizes them,
but storing one would only make the widget answer "I can't apply that kind of
change yet". Neither path stores a change outside this list.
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
    }
)

# The views select_view can open; VIEW_PATHS in the widget.
WIDGET_VIEWS = frozenset({"list", "gantt", "board", "calendar"})

CAN_DO = (
    "I can show or hide columns and overview widgets, move overview widgets, "
    "filter, sort or group the work packages, and switch views."
)


def applies(capability: Capability) -> bool:
    return capability.ui_change.get("action") in WIDGET_ACTIONS


def not_applicable_message(capability: Capability) -> str:
    return (
        f'I recognized "{capability.name}", but I can\'t make that kind of change '
        f"yet. {CAN_DO}"
    )
