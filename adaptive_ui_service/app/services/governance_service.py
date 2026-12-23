# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from jsonschema import Draft202012Validator
from loguru import logger
from referencing import Registry, Resource

from adaptive_ui_service.app.models import component_spec
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.retrieval import ScoredCapability
from adaptive_ui_service.app.services.data_sources import Violation, spec_violation
from adaptive_ui_service.app.services.permissions_service import (
    PermissionSet,
    ProjectAccess,
)

SCHEMA_PATH = Path(__file__).parents[2] / "schemas" / "diff.json"

APPROVED_MESSAGE = "Proposed action approved."
PERMISSION_REJECTED_MESSAGE = "You do not have permission to perform this action."
PROJECT_REJECTED_MESSAGE = (
    "You can only show data from projects you are a member of, so I didn't make this "
    "component."
)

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
        "set_query",
        "set_calendar_view",
        "reorder_sections",
        "hide_inactive_modules",
        "manage_widget",
        "toggle_module_visibility",
        # Generated components (T6.1); the widget renders them from T6.7 on.
        "add_component",
        "remove_component",
        # Recognized so the safety gate can apply its project-scope rule.
        "bulk_update",
    }
)

# Several changes stored as one version (T4.4); every step is gated.
COMPOSITE_ACTION = "composite"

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
def _spec_schema() -> dict[str, Any]:
    return json.loads(component_spec.SCHEMA_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _diff_validator() -> Draft202012Validator:
    registry = Registry().with_resource(
        component_spec.SCHEMA_ID, Resource.from_contents(_spec_schema())
    )
    return Draft202012Validator(
        json.loads(SCHEMA_PATH.read_text(encoding="utf-8")), registry=registry
    )


@lru_cache(maxsize=1)
def _spec_validator() -> Draft202012Validator:
    return Draft202012Validator(_spec_schema())


def _first_error(
    validator: Draft202012Validator, instance: Any, root: str
) -> str | None:
    errors = sorted(
        validator.iter_errors(instance),
        key=lambda error: list(error.absolute_path),
    )
    if not errors:
        return None
    error = errors[0]
    location = ".".join(str(part) for part in error.absolute_path) or root
    return f"Schema validation failed at {location}: {error.message}"


@dataclass(frozen=True)
class GovernanceDecision:
    status: Literal["approved", "rejected"]
    reasons: tuple[str, ...]
    message: str

    @property
    def approved(self) -> bool:
        return self.status == "approved"


def validate_diff(diff: Any) -> GateResult:
    """Gate 1: validate the proposed diff's structure."""
    reason = _first_error(_diff_validator(), diff, "diff")
    if reason:
        return GateResult(passed=False, reason=reason)

    mismatch = _component_id_mismatch(diff)
    if mismatch:
        return GateResult(passed=False, reason=mismatch)

    return GateResult(passed=True, reason="Diff matches the capability schema.")


def validate_component_spec(spec: Any) -> GateResult:
    """Validate a component spec on its own, e.g. before it is wrapped in a diff."""
    reason = _first_error(_spec_validator(), spec, "spec")
    if reason:
        return GateResult(passed=False, reason=reason)
    return GateResult(passed=True, reason="Spec matches the component schema.")


def _steps(diff: dict) -> list[dict]:
    return diff["value"] if diff.get("action") == COMPOSITE_ACTION else [diff]


def _component_id_mismatch(diff: dict) -> str | None:
    for step in _steps(diff):
        if (
            step.get("action") == "add_component"
            and step["target"] != step["value"]["id"]
        ):
            return (
                "Schema validation failed at target: an added component's target "
                f"must be its spec id {step['value']['id']!r}."
            )
    return None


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

    if action == COMPOSITE_ACTION:
        for step in diff["value"]:
            result = classify_safety(step, project_scope=project_scope)
            if not result.passed:
                return result
        return GateResult(passed=True, reason="Every step passed the safety checks.")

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


def missing_permissions(
    required_permissions: Collection[str],
    permission_set: PermissionSet,
) -> list[str]:
    """The required permissions the user lacks, sorted."""
    return sorted(set(required_permissions) - set(permission_set.permissions))


def permission_rejected_message(missing: Sequence[str]) -> str:
    """Plain-language refusal naming the missing permissions, never the capability."""
    names = [f'"{name.replace("_", " ").capitalize()}"' for name in missing]
    if not names:
        return PERMISSION_REJECTED_MESSAGE
    if len(names) == 1:
        return f"{PERMISSION_REJECTED_MESSAGE} It needs the {names[0]} permission."
    return (
        f"{PERMISSION_REJECTED_MESSAGE} It needs these permissions: {', '.join(names)}."
    )


def check_permissions(
    required_permissions: Collection[str],
    permission_set: PermissionSet,
) -> GateResult:
    """Gate 3: require every permission the capability declares."""
    missing = missing_permissions(required_permissions, permission_set)

    if missing:
        return GateResult(
            passed=False,
            reason=f"Missing required permissions: {', '.join(missing)}.",
        )

    return GateResult(passed=True, reason="User holds the required permissions.")


def check_component_permissions(spec: dict, access: ProjectAccess) -> GateResult:
    """Gate 3 for a schema-valid spec: the user may read everything it asks for.

    The spec is refused as a whole and never changed.
    """
    violation = spec_violation(spec, access)
    if violation:
        return GateResult(passed=False, reason=violation.reason)
    return GateResult(passed=True, reason="User may read everything the spec asks for.")


def _violation_message(violation: Violation) -> str:
    if violation.missing:
        return permission_rejected_message(violation.missing)
    return PROJECT_REJECTED_MESSAGE


def _component_violation(diff: dict, access: ProjectAccess | None) -> Violation | None:
    for step in _steps(diff):
        if step["action"] != "add_component":
            continue
        if access is None:
            return Violation("Component refused: project access was not provided.")
        violation = spec_violation(step["value"], access)
        if violation:
            return violation
    return None


def govern(
    proposal: Capability,
    permission_set: PermissionSet,
    project_access: ProjectAccess | None = None,
) -> GovernanceDecision:
    """Run the schema, safety and permission gates, stopping at the first failure.

    A change that adds a component needs ``project_access`` and is refused without
    it. A rejection is logged and has no other side effect.
    """
    project_scope = (
        {permission_set.project_id} if permission_set.project_id > 0 else None
    )
    schema_result, safety_result = run_governance_gates(
        proposal.ui_change,
        project_scope=project_scope,
    )

    for result in (schema_result, safety_result):
        if not result.passed:
            return _reject(
                proposal,
                permission_set,
                reason=result.reason,
                message=f"Proposed action rejected: {result.reason}",
            )

    permission_result = check_permissions(
        proposal.required_permissions,
        permission_set,
    )
    if not permission_result.passed:
        return _reject(
            proposal,
            permission_set,
            reason=permission_result.reason,
            message=permission_rejected_message(
                missing_permissions(proposal.required_permissions, permission_set)
            ),
        )

    violation = _component_violation(proposal.ui_change, project_access)
    if violation:
        return _reject(
            proposal,
            permission_set,
            reason=violation.reason,
            message=_violation_message(violation),
        )

    return GovernanceDecision(
        status="approved",
        reasons=(schema_result.reason, safety_result.reason, permission_result.reason),
        message=APPROVED_MESSAGE,
    )


def _reject(
    proposal: Capability,
    permission_set: PermissionSet,
    *,
    reason: str,
    message: str,
) -> GovernanceDecision:
    logger.bind(
        user_id=permission_set.user_id,
        project_id=permission_set.project_id or None,
        capability_id=proposal.capability_id,
        reason=reason,
    ).warning("governance_rejected")

    return GovernanceDecision(status="rejected", reasons=(reason,), message=message)
