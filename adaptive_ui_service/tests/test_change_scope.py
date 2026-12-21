# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.services.change_scope import required_permissions
from adaptive_ui_service.app.services.slow_path_service import build_proposal

CAPABILITIES = load_manifest()
MANIFEST = {capability.capability_id: capability for capability in CAPABILITIES}
HIDE_NEWS = {"action": "toggle_visibility", "target": "#grids-widgets-news-box"}


def test_permissions_come_from_the_target_not_the_cheapest_capability() -> None:
    chart = {"action": "toggle_visibility", "target": "#time-chart-panel"}

    assert required_permissions(chart, CAPABILITIES) == {
        "view_project",
        "view_work_packages",
    }
    assert required_permissions(HIDE_NEWS, CAPABILITIES) == {"view_project"}


def test_an_adapted_proposal_cannot_borrow_its_bases_permissions() -> None:
    proposal = build_proposal(
        {
            "base_capability_id": "widget_hide_news",
            "name": "Hide chart",
            "description": "Hide the time chart.",
            "target": "#time-chart-panel",
        },
        MANIFEST,
        {"widget_hide_news"},
    )

    assert proposal.required_permissions == ["view_project", "view_work_packages"]
