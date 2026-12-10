# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import pytest

from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.services.change_scope import (
    capability_for_change,
    required_permissions,
)
from adaptive_ui_service.app.services.slow_path_service import build_proposal
from adaptive_ui_service.app.services.widget_support import applies

CAPABILITIES = load_manifest()
MANIFEST = {capability.capability_id: capability for capability in CAPABILITIES}
HIDE_NEWS = {"action": "toggle_visibility", "target": "#grids-widgets-news-box"}
MOVE_MEMBERS = {"action": "move_widget", "target": "members", "value": "top"}


def test_every_change_the_widget_can_apply_is_offered_with_its_permissions() -> None:
    for capability in CAPABILITIES:
        if not applies(capability):
            continue
        direct = capability_for_change(capability.ui_change, CAPABILITIES)
        assert direct is not None, capability.capability_id
        assert set(capability.required_permissions) <= set(
            direct.required_permissions
        ), capability.capability_id


@pytest.mark.parametrize(
    "change",
    [
        {"action": "toggle_visibility", "target": "#main-menu", "value": False},
        {"action": "move_widget", "target": "sidebar", "value": "top"},
        {"action": "select_view", "target": "work_packages", "value": "admin"},
        {"action": "set_grouping", "target": "#time-chart-panel", "value": "month"},
        {"action": "bulk_update", "target": "work_packages", "value": "closed"},
        {
            "action": "composite",
            "target": "view",
            "value": [
                HIDE_NEWS,
                {"action": "toggle_visibility", "target": "#main-menu", "value": False},
            ],
        },
    ],
    ids=[
        "unknown-panel",
        "unknown-widget",
        "unknown-view",
        "cannot-apply",
        "bulk-update",
        "one-bad-step",
    ],
)
def test_a_change_the_assistant_never_offers_has_no_capability(change: dict) -> None:
    assert capability_for_change(change, CAPABILITIES) is None


def test_any_column_id_is_a_column_change() -> None:
    change = {
        "action": "set_column_visibility",
        "target": "customField7",
        "value": True,
    }

    capability = capability_for_change(change, CAPABILITIES)

    assert capability.required_permissions == ["view_work_packages"]


def test_a_composite_needs_every_permission_its_steps_need() -> None:
    change = {
        "action": "composite",
        "target": "view",
        "value": [HIDE_NEWS, MOVE_MEMBERS],
    }

    capability = capability_for_change(change, CAPABILITIES)

    assert capability.required_permissions == ["manage_dashboards", "view_project"]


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
