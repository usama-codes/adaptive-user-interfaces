from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from adaptive_ui_service.app.models.retrieval import ScoredCapability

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


@lru_cache(maxsize=1)
def _diff_validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def validate_diff(diff: Any) -> GateResult:
    """Gate 1: validate the proposed diff's structure."""
    errors = sorted(
        _diff_validator().iter_errors(diff),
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


def screen_candidates(
    candidates: Sequence[ScoredCapability],
    project_scope: Collection[int] | None = None,
) -> tuple[list[ScoredCapability], str | None]:
    """Keep candidates whose diff passes gates 1 and 2.

    Also returns the first rejection reason, in candidate order, or None.
    """
    safe_candidates: list[ScoredCapability] = []
    first_rejection: str | None = None

    for candidate in candidates:
        for result in run_governance_gates(
            candidate.capability.ui_change,
            project_scope=project_scope,
        ):
            if not result.passed:
                first_rejection = first_rejection or result.reason
                break
        else:
            safe_candidates.append(candidate)

    return safe_candidates, first_rejection
