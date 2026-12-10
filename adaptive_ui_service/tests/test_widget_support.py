# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import re
from pathlib import Path

from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.services.widget_support import (
    WIDGET_ACTIONS,
    WIDGET_VIEWS,
    applies,
)

WIDGET_JS = Path(__file__).parents[2] / "widget" / "adaptive-intent-widget.js"


def _widget_handlers() -> set[str]:
    source = WIDGET_JS.read_text(encoding="utf-8")
    block = source.split("const CHANGE_HANDLERS = {", 1)[1].split("\n  };", 1)[0]
    return set(re.findall(r"^    ([a-z_]+)\(state, change\) \{", block, re.MULTILINE))


def test_the_list_matches_the_widget_handlers() -> None:
    assert _widget_handlers() == WIDGET_ACTIONS


def test_the_views_match_the_widget() -> None:
    source = WIDGET_JS.read_text(encoding="utf-8")
    block = source.split("const VIEW_PATHS = {", 1)[1].split("};", 1)[0]
    assert set(re.findall(r"^\s+([a-z]+):", block, re.MULTILINE)) == WIDGET_VIEWS


def test_the_manifest_entries_the_widget_cannot_apply() -> None:
    unsupported = {
        capability.capability_id
        for capability in load_manifest()
        if not applies(capability)
    }

    # Kept so retrieval still recognizes them; they are answered, never stored.
    assert unsupported == {
        "time_chart_group_by_week",
        "time_chart_group_by_month",
        "time_chart_set_date_range",
        "view_toggle_grouping_row",
        "view_expand_all_hierarchies",
        "view_collapse_all_hierarchies",
        "column_manage_custom_fields",
        "widget_reorder_overview_sections",
        "widget_hide_inactive_modules",
        "versions_panel_manage",
        "member_widget_manage",
        "module_visibility_toggle",
    }
