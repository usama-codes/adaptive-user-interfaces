# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Which changes the assistant offers, and the permissions each one needs.

A change the slow path adapts from a manifest capability may only name something
the page has, and it needs every permission the manifest asks for the same action
on the same target. A cheaper capability's permissions cannot be borrowed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services.widget_placement import WIDGET_ALIASES

COLUMN_ID = re.compile(r"^[A-Za-z][\w-]{0,63}$")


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
