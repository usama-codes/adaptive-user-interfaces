import pytest
from loguru import logger

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services.governance_service import (
    PERMISSION_REJECTED_MESSAGE,
    classify_safety,
    govern,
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
    assert decision.message == PERMISSION_REJECTED_MESSAGE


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
        _query({"filters": [{"field": "subject", "operator": "~", "values": ["x"]}]}),
        _query({"filters": [{"field": "status", "operator": "=", "values": ["1"]}]}),
        _query(
            {"filters": [{"field": "assignee", "operator": "=", "values": ["1; drop"]}]}
        ),
        _query({"filters": [{"field": "dueDate", "operator": "o", "values": []}]}),
        _query({"sort_by": {"field": "password", "direction": "asc"}}),
        _query({"group_by": "everything"}),
        _query({}),
        _query("status=open"),
        {"action": "set_query", "target": "boards", "value": {"group_by": "status"}},
        {"action": "set_column_visibility", "target": "status", "value": {"x": 1}},
        {"action": "move_widget", "target": "news", "value": "sidebar"},
    ],
)
def test_invalid_query_and_position_values_fail_the_schema_gate(diff: dict) -> None:
    schema_result, _safety_result = run_governance_gates(diff)

    assert not schema_result.passed


MY_TASKS = _query(
    {"filters": [{"field": "assigneeOrGroup", "operator": "=", "values": ["me"]}]}
)
SORT_BY_DUE_DATE = _query({"sort_by": {"field": "dueDate", "direction": "asc"}})


def _composite(*steps: dict) -> dict:
    return {"action": "composite", "target": "view", "steps": list(steps)}


def test_a_composite_of_valid_steps_passes_both_gates() -> None:
    schema_result, safety_result = run_governance_gates(
        _composite(MY_TASKS, SORT_BY_DUE_DATE, VALID_DIFF)
    )

    assert schema_result.passed, schema_result.reason
    assert safety_result.passed


@pytest.mark.parametrize(
    "diff",
    [
        _composite(MY_TASKS),
        _composite(*[VALID_DIFF] * 9),
        _composite(MY_TASKS, _query({"group_by": "everything"})),
        _composite(MY_TASKS, _composite(VALID_DIFF, SORT_BY_DUE_DATE)),
        {**_composite(MY_TASKS, VALID_DIFF), "target": "work_packages"},
        {**_composite(MY_TASKS, VALID_DIFF), "value": "x"},
        {"action": "composite", "target": "view"},
        {**VALID_DIFF, "steps": [MY_TASKS, SORT_BY_DUE_DATE]},
    ],
)
def test_malformed_composites_fail_the_schema_gate(diff: dict) -> None:
    schema_result, _safety_result = run_governance_gates(diff)

    assert not schema_result.passed


@pytest.mark.parametrize(
    ("step", "reason"),
    [
        ({"action": "delete", "target": "work_packages"}, "Step 2: Destructive"),
        ({"action": "teleport", "target": "everything"}, "Step 2: Unknown action"),
        (
            {"action": "bulk_update", "target": "work_packages", "project_id": 99},
            "Step 2: Bulk",
        ),
    ],
)
def test_one_unsafe_step_rejects_the_whole_composite(step: dict, reason: str) -> None:
    schema_result, safety_result = run_governance_gates(
        _composite(VALID_DIFF, step), project_scope={10}
    )

    assert schema_result.passed, schema_result.reason
    assert not safety_result.passed
    assert safety_result.reason.startswith(reason)


def test_a_composite_needs_every_step_permission() -> None:
    composite = Capability(
        capability_id="composite_summary_last",
        name="Summary last, no assignee",
        description="Hide the Assignee column; Move the summary to the bottom",
        category="composite",
        required_permissions=["manage_dashboards", "view_work_packages"],
        ui_change=_composite(
            VALID_DIFF,
            {"action": "move_widget", "target": "project_summary", "value": "bottom"},
        ),
    )

    assert govern(composite, ADMIN).approved
    viewer = govern(composite, VIEWER)
    assert not viewer.approved
    assert viewer.message == PERMISSION_REJECTED_MESSAGE
