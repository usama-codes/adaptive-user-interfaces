from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA_PATH = Path(__file__).parents[2] / "schemas" / "diff.json"

SUPPORTED_ACTIONS = frozenset(
    {
        "toggle_visibility",
        "set_grouping",
        "set_date_range",
        "select_view",
        "toggle_grouping_row",
        "expand_all",
        "collapse_all",
        "set_column_visibility",
        "manage_custom_field_columns",
        "move_widget",
        "reorder_sections",
        "hide_inactive_modules",
        "manage_widget",
        "toggle_module_visibility",
        # Recognized so the safety gate can apply its project-scope rule.
        "bulk_update",
    }
)

DESTRUCTIVE_ACTIONS = frozenset(
    {
        "delete",
        "delete_all",
        "destroy",
        "remove",
        "bulk_delete",
    }
)


@dataclass(frozen=True)
class GateResult:
    passed: bool
    reason: str


def _load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def validate_diff(diff: Any) -> GateResult:
    """Gate 1: validate the proposed diff's structure."""
    validator = Draft202012Validator(_load_schema())
    errors = sorted(
        validator.iter_errors(diff),
        key=lambda error: list(error.absolute_path),
    )

    if errors:
        error = errors[0]
        location = ".".join(str(part) for part in error.absolute_path) or "diff"
        return GateResult(
            passed=False,
            reason=f"Schema validation failed at {location}: {error.message}",
        )

    return GateResult(passed=True, reason="Diff matches the capability schema.")


def classify_safety(
    diff: Any,
    project_scope: Collection[int] | None = None,
) -> GateResult:
    """Gate 2: reject destructive, unknown, and out-of-scope actions."""
    if not isinstance(diff, dict):
        return GateResult(
            passed=False,
            reason="Safety check requires a schema-valid diff object.",
        )

    action = diff["action"]

    if action in DESTRUCTIVE_ACTIONS:
        return GateResult(
            passed=False,
            reason=f"Destructive action '{action}' is not allowed.",
        )

    if action not in SUPPORTED_ACTIONS:
        return GateResult(
            passed=False,
            reason=f"Unknown action type '{action}' is not supported.",
        )

    if action == "bulk_update":
        project_id = diff.get("project_id")

        if project_scope is None:
            return GateResult(
                passed=False,
                reason="Bulk update rejected: project scope was not provided.",
            )

        if project_id is None or project_id not in project_scope:
            return GateResult(
                passed=False,
                reason=(
                    f"Bulk update rejected: project {project_id!r} "
                    "is outside the user's project scope."
                ),
            )

    return GateResult(passed=True, reason="Action passed the safety checks.")


def run_governance_gates(
    diff: Any,
    project_scope: Collection[int] | None = None,
) -> tuple[GateResult, GateResult]:
    """Run schema validation before safety classification.

    Gate 2 is skipped when Gate 1 fails.
    """
    schema_result = validate_diff(diff)

    if not schema_result.passed:
        return (
            schema_result,
            GateResult(
                passed=False,
                reason="Safety check skipped because schema validation failed.",
            ),
        )

    safety_result = classify_safety(diff, project_scope=project_scope)
    return schema_result, safety_result
