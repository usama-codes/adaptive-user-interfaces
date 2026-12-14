# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Which changes the assistant offers, and the permissions each one needs.

A change that is not taken from the manifest as it is (adapted by the slow path
or written directly with `POST /diffs`) may only name something the page has,
and it needs every permission the manifest asks for the same action on the same
target. A cheaper capability's permissions cannot be borrowed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services.governance_service import COMPOSITE_ACTION
from adaptive_ui_service.app.services.widget_placement import WIDGET_ALIASES
from adaptive_ui_service.app.services.widget_support import WIDGET_VIEWS, applies

COLUMN_ID = re.compile(r"^[A-Za-z][\w-]{0,63}$")
NOT_OFFERED_REASON = "not a change the assistant can make"


def known_targets(action: str, capabilities: Iterable[Capability]) -> set[str] | None:
    """The targets the page has for `action`; None when any column id will do."""
    if action == "set_column_visibility":
        return None
    if action == "move_widget":
        return set(WIDGET_ALIASES)
    return {
        capability.ui_change.get("target")
        for capability in capabilities
        if capability.ui_change.get("action") == action
    }


def required_permissions(
    change: dict[str, Any], capabilities: Iterable[Capability]
) -> set[str]:
    """Every permission the manifest asks for this action on this target, or for
    the action anywhere when no capability names the target."""
    same_action = [
        capability
        for capability in capabilities
        if capability.ui_change.get("action") == change.get("action")
    ]
    same_target = [
        capability
        for capability in same_action
        if capability.ui_change.get("target") == change.get("target")
    ] or same_action
    return {
        permission
        for capability in same_target
        for permission in capability.required_permissions
    }


def _offered(step: dict[str, Any], capabilities: Sequence[Capability]) -> bool:
    action = step.get("action")
    target = step.get("target")
    if not isinstance(target, str) or not any(
        capability.ui_change.get("action") == action for capability in capabilities
    ):
        return False
    if action == "select_view" and step.get("value") not in WIDGET_VIEWS:
        return False
    known = known_targets(action, capabilities)
    return COLUMN_ID.fullmatch(target) is not None if known is None else target in known


def capability_for_change(
    change: dict[str, Any], capabilities: Sequence[Capability]
) -> Capability | None:
    """A schema-valid change written directly, as a capability that needs every
    permission its steps need; None when the assistant never offers it."""
    applicable = [capability for capability in capabilities if applies(capability)]
    steps = change["value"] if change.get("action") == COMPOSITE_ACTION else [change]
    if not all(_offered(step, applicable) for step in steps):
        return None
    return Capability(
        capability_id="direct_change",
        name="Direct change",
        description="A change written to the diff store directly.",
        category="direct",
        required_permissions=sorted(
            set().union(*(required_permissions(step, applicable) for step in steps))
        ),
        ui_change=change,
    )
