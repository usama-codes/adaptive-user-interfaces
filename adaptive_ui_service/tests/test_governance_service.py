import pytest

from adaptive_ui_service.app.services.governance_service import (
    classify_safety,
    run_governance_gates,
    validate_diff,
)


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
        schema_result, safety_result = run_governance_gates(
            capability["ui_change"]
        )
        assert schema_result.passed, (
            capability["capability_id"],
            schema_result.reason,
        )
        assert safety_result.passed, (
            capability["capability_id"],
            safety_result.reason,
        )
