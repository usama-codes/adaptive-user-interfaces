# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import pytest
from loguru import logger

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services.governance_service import (
    PERMISSION_REJECTED_MESSAGE,
    classify_safety,
    govern,
    permission_rejected_message,
    run_governance_gates,
)
from adaptive_ui_service.app.services.permissions_service import PermissionSet

ADMIN = PermissionSet(
    user_id=1,
    project_id=10,
    permissions=["view_work_packages", "manage_dashboards"],
)
VIEWER = PermissionSet(user_id=2, project_id=10, permissions=["view_work_packages"])

VALID_DIFF = {
    "action": "set_column_visibility",
    "target": "assignedTo",
    "value": False,
}


def test_valid_diff_passes_both_governance_gates() -> None:
    schema_result, safety_result = run_governance_gates(VALID_DIFF)

    assert schema_result.passed is True
    assert safety_result.passed is True


def test_malformed_diff_fails_schema_gate() -> None:
    schema_result, safety_result = run_governance_gates(
        {"action": "set_column_visibility", "value": False}
    )

    assert schema_result.passed is False
    assert "target" in schema_result.reason
    assert safety_result.passed is False
    assert "skipped" in safety_result.reason


@pytest.mark.parametrize("action", ["delete", "delete_all", "destroy", "remove"])
def test_destructive_actions_fail_safety_gate(action: str) -> None:
    diff = {"action": action, "target": "work_packages"}

    result = classify_safety(diff)

    assert result.passed is False
    assert "Destructive action" in result.reason


def test_unknown_action_fails_safety_gate() -> None:
    diff = {"action": "execute_arbitrary_code", "target": "project"}

    schema_result, safety_result = run_governance_gates(diff)

    assert schema_result.passed is True
    assert safety_result.passed is False
    assert "Unknown action type" in safety_result.reason


def test_bulk_update_outside_project_scope_is_rejected() -> None:
    diff = {
        "action": "bulk_update",
        "target": "work_packages",
        "project_id": 99,
    }

    schema_result, safety_result = run_governance_gates(
        diff,
        project_scope={10, 20},
    )

    assert schema_result.passed is True
    assert safety_result.passed is False
    assert "outside the user's project scope" in safety_result.reason


def test_bulk_update_inside_project_scope_passes() -> None:
    diff = {
        "action": "bulk_update",
        "target": "work_packages",
        "project_id": 10,
    }

    schema_result, safety_result = run_governance_gates(
        diff,
        project_scope={10, 20},
    )

    assert schema_result.passed is True
    assert safety_result.passed is True


def test_bulk_update_without_project_scope_is_rejected() -> None:
    diff = {
        "action": "bulk_update",
        "target": "work_packages",
        "project_id": 10,
    }

    result = classify_safety(diff)

    assert result.passed is False
    assert "scope was not provided" in result.reason


def test_manifest_action_payloads_pass_schema_and_safety() -> None:
    import json
    from pathlib import Path

    manifest_path = Path(__file__).parents[1] / "data" / "capability_manifest.json"
    capabilities = json.loads(manifest_path.read_text(encoding="utf-8"))

    for capability in capabilities:
        schema_result, safety_result = run_governance_gates(capability["ui_change"])
        assert schema_result.passed, (
            capability["capability_id"],
            schema_result.reason,
        )
        assert safety_result.passed, (
            capability["capability_id"],
            safety_result.reason,
        )


def test_admin_is_approved_for_elevated_capability(
    capabilities: list[Capability],
) -> None:
    decision = govern(capabilities[4], ADMIN)

    assert decision.status == "approved"
    assert decision.approved is True
    assert len(decision.reasons) == 3


def test_viewer_is_rejected_for_elevated_capability(
    capabilities: list[Capability],
) -> None:
    decision = govern(capabilities[4], VIEWER)

    assert decision.status == "rejected"
    assert decision.reasons == ("Missing required permissions: manage_dashboards.",)
    assert decision.message == (
        f'{PERMISSION_REJECTED_MESSAGE} It needs the "Manage dashboards" permission.'
    )


def test_admin_is_still_rejected_for_destructive_capability(
    capabilities: list[Capability],
) -> None:
    destructive = capabilities[4].model_copy(
        update={"ui_change": {"action": "delete", "target": "project_summary"}}
    )

    decision = govern(destructive, ADMIN)

    assert decision.status == "rejected"
    assert "Destructive action 'delete'" in decision.message


def test_schema_gate_is_reported_before_permission_gate(
    capabilities: list[Capability],
) -> None:
    malformed = capabilities[4].model_copy(update={"ui_change": {"action": "x"}})

    decision = govern(malformed, VIEWER)

    assert len(decision.reasons) == 1
    assert decision.reasons[0].startswith("Schema validation failed")


def test_rejection_logs_user_capability_and_reason_without_side_effects(
    capabilities: list[Capability],
) -> None:
    proposal = capabilities[4]
    proposal_before = proposal.model_dump()
    permissions_before = list(VIEWER.permissions)
    records: list[dict] = []
    sink_id = logger.add(lambda message: records.append(message.record))

    try:
        govern(proposal, VIEWER)
    finally:
        logger.remove(sink_id)

    assert [record["message"] for record in records] == ["governance_rejected"]
    assert records[0]["extra"] == {
        "user_id": 2,
        "project_id": 10,
        "capability_id": proposal.capability_id,
        "reason": "Missing required permissions: manage_dashboards.",
    }
    assert proposal.model_dump() == proposal_before
    assert VIEWER.permissions == permissions_before


def _query(value: object) -> dict:
    return {"action": "set_query", "target": "work_packages", "value": value}


@pytest.mark.parametrize(
    "value",
    [
        {"filters": [{"field": "assigneeOrGroup", "operator": "=", "values": ["me"]}]},
        {"filters": [{"field": "dueDate", "operator": "<t-", "values": ["1"]}]},
        {"filters": [{"field": "status", "operator": "o", "values": []}]},
        {"remove_filters": ["assigneeOrGroup"], "group_by": None},
        {"sort_by": {"field": "dueDate", "direction": "asc"}, "group_by": "status"},
    ],
)
def test_valid_query_changes_pass_both_gates(value: dict) -> None:
    schema_result, safety_result = run_governance_gates(_query(value))

    assert schema_result.passed, schema_result.reason
    assert safety_result.passed


@pytest.mark.parametrize(
    "diff",
    [
        _query({"filters": [{"field": "status", "operator": "between", "values": []}]}),
        _query({"filters": [{"field": "1status", "operator": "=", "values": []}]}),
        _query({"filters": [{"field": "subject", "operator": "~", "values": ["<b>"]}]}),
        _query({"sort_by": {"field": "a b", "direction": "asc"}}),
        _query({"group_by": "x;y"}),
        _query({}),
        _query("status=open"),
        {"action": "set_query", "target": "boards", "value": {"group_by": "status"}},
        {"action": "set_column_visibility", "target": "status", "value": {"x": 1}},
        {"action": "move_widget", "target": "news", "value": "sidebar"},
        {"action": "toggle_visibility", "target": ".x, body", "value": False},
        {"action": "set_column_visibility", "target": "a} body {x", "value": False},
        {"action": "toggle_visibility", "target": "#" + "a" * 65, "value": False},
        {"action": "select_view", "target": "work_packages", "value": "a" * 65},
    ],
)
def test_invalid_query_and_position_values_fail_the_schema_gate(diff: dict) -> None:
    # Whether a field, operator or value exists is the option catalogue's
    # check (test_option_catalogue.py); the schema checks their shape.
    schema_result, _safety_result = run_governance_gates(diff)

    assert not schema_result.passed


HIDE_AUTHOR = {"action": "set_column_visibility", "target": "author", "value": False}
OVERDUE = _query(
    {"filters": [{"field": "dueDate", "operator": "<t-", "values": ["1"]}]}
)


def _composite(*steps: object) -> dict:
    return {"action": "composite", "target": "view", "value": list(steps)}


def test_a_composite_of_valid_steps_passes_both_gates() -> None:
    schema_result, safety_result = run_governance_gates(
        _composite(OVERDUE, HIDE_AUTHOR)
    )

    assert schema_result.passed, schema_result.reason
    assert safety_result.passed


@pytest.mark.parametrize(
    ("diff", "gate"),
    [
        # One schema-invalid step fails the whole change.
        (_composite(OVERDUE, {**HIDE_AUTHOR, "value": {"x": 1}}), "schema"),
        (_composite(OVERDUE), "schema"),
        (_composite(*[HIDE_AUTHOR] * 9), "schema"),
        (_composite(OVERDUE, _composite(HIDE_AUTHOR, OVERDUE)), "schema"),
        ({**_composite(OVERDUE, HIDE_AUTHOR), "target": "work_packages"}, "schema"),
        (
            _composite(OVERDUE, {"action": "delete", "target": "work_packages"}),
            "safety",
        ),
        (
            _composite(OVERDUE, {"action": "launch", "target": "work_packages"}),
            "safety",
        ),
    ],
    ids=[
        "invalid-step",
        "one-step",
        "too-many",
        "nested",
        "wrong-target",
        "destructive-step",
        "unknown-step",
    ],
)
def test_a_composite_with_one_bad_step_fails(diff: dict, gate: str) -> None:
    schema_result, safety_result = run_governance_gates(diff)

    if gate == "schema":
        assert not schema_result.passed
    else:
        assert schema_result.passed, schema_result.reason
        assert not safety_result.passed


CHART = "#time-chart-panel"


@pytest.mark.parametrize(
    "diff",
    [
        {"action": "set_grouping", "target": CHART, "value": "day"},
        {"action": "set_grouping", "target": CHART, "value": "month"},
        {"action": "set_date_range", "target": CHART, "value": "last_14_days"},
        {"action": "set_date_range", "target": CHART, "value": "this_quarter"},
        {
            "action": "set_date_range",
            "target": CHART,
            "value": {"from": "2026-11-01", "to": "2026-11-30"},
        },
        {"action": "expand_all", "target": "work_packages"},
        {"action": "collapse_all", "target": "work_packages"},
    ],
)
def test_chart_and_group_changes_pass_both_gates(diff: dict) -> None:
    schema_result, safety_result = run_governance_gates(diff)

    assert schema_result.passed, schema_result.reason
    assert safety_result.passed


@pytest.mark.parametrize(
    "diff",
    [
        {"action": "set_grouping", "target": CHART, "value": "year"},
        {"action": "set_grouping", "target": CHART, "value": "hour"},
        {"action": "set_grouping", "target": CHART},
        {"action": "set_grouping", "target": "work_packages", "value": "week"},
        {"action": "set_date_range", "target": CHART, "value": "last_century"},
        {"action": "set_date_range", "target": CHART, "value": 30},
        {"action": "set_date_range", "target": CHART, "value": {"from": "2026-11-01"}},
        {
            "action": "set_date_range",
            "target": CHART,
            "value": {"from": "2026-13-01", "to": "2026-11-30"},
        },
        {
            "action": "set_date_range",
            "target": CHART,
            "value": {"from": "2026-11-01", "to": "2026-11-30", "x": "1"},
        },
        {
            "action": "set_date_range",
            "target": "#grids-widgets-news-box",
            "value": "this_week",
        },
        {"action": "expand_all", "target": "work_packages", "value": True},
        {"action": "collapse_all", "target": "#main-menu"},
        {"action": "toggle_visibility", "target": CHART, "value": {"from": "x"}},
    ],
)
def test_unknown_groupings_and_ranges_fail_the_schema_gate(diff: dict) -> None:
    schema_result, _safety_result = run_governance_gates(diff)

    assert not schema_result.passed


def test_permission_message_names_each_missing_permission() -> None:
    assert permission_rejected_message(["manage_members", "view_work_packages"]) == (
        f"{PERMISSION_REJECTED_MESSAGE} It needs these permissions: "
        '"Manage members", "View work packages".'
    )
    assert permission_rejected_message([]) == PERMISSION_REJECTED_MESSAGE
