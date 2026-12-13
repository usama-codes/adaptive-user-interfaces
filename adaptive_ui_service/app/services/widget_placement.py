# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Where a moved overview widget goes.

The destination is read from the request text, so it also works on the fast
path, where no language model runs. The model's destination is used only when
the text names none. The result is the move's `value`: ``top``, ``bottom``,
``before:<widget>`` or ``after:<widget>``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services.governance_service import validate_diff
from adaptive_ui_service.app.services.router import RouteDecision

MOVE_ACTION = "move_widget"
POSITION_PATTERN = re.compile(r"^(top|bottom|(before|after):[a-z][a-z_]*)$")

NO_SUCH_AREA_MESSAGE = (
    "The project overview has no sidebar or side panel. I can move a widget to "
    "the top or the bottom of the overview, or above or below another widget, "
    'for example "move the news widget below the members widget".'
)

WHERE_QUESTION = (
    "Where should the {widget} go? I can move it to the top or the bottom of the "
    "overview, or above or below another widget."
)

# How people name each widget, longest first within a widget so "budget by
# cost type" is not read as "budget".
WIDGET_ALIASES: dict[str, tuple[str, ...]] = {
    "project_summary": ("project summary", "project status", "summary", "status"),
    "project_description": ("project description", "description"),
    "work_packages_graph": (
        "work package chart",
        "work-package chart",
        "work packages graph",
        "work package graph",
        "project timeline",
        "timeline",
        "chart",
    ),
    "subitems": ("subitems", "sub-items", "subprojects", "sub projects"),
    "meetings": ("meetings", "meeting"),
    "members": ("members", "member", "team"),
    "news": ("news",),
    "budget_by_cost_type": ("budget by cost type", "cost type"),
    "budget_totals": ("budget totals", "budget total", "budgets", "budget"),
    "actual_costs": ("actual costs", "costs by month", "costs"),
}

_NO_SUCH_AREA = re.compile(
    r"\b(side ?bar|side ?panel|secondary panel|right column|left column|"
    r"right side|left side|right-hand side|left-hand side)\b"
)
# "To another position" stays a move to the top: the authored baseline (C-018,
# C-020) expects it.
_VAGUE = re.compile(r"\b(somewhere else|elsewhere|out of the way)\b")
_BOTTOM = re.compile(r"\b(bottom|end|last)\b")
_TOP = re.compile(r"\b(top|start|first|beginning)\b")
_BEFORE = r"(?:above|before|over|ahead of|on top of)"
_AFTER = r"(?:below|under|underneath|beneath|after)"
_NO_SUCH_AREA_DESTINATIONS = frozenset({"sidebar", "secondary_panel"})


class NoSuchArea(Exception):
    """The request names an area the overview does not have."""


def _alias_pattern() -> str:
    aliases = sorted(
        (alias for names in WIDGET_ALIASES.values() for alias in names),
        key=len,
        reverse=True,
    )
    return "|".join(re.escape(alias) for alias in aliases)


_WIDGET = _alias_pattern()
_RELATIVE = re.compile(
    rf"\b(?P<where>{_BEFORE}|{_AFTER})\s+(?:the\s+)?(?P<widget>{_WIDGET})\b"
)
_ANY_WIDGET = re.compile(rf"\b(?P<widget>{_WIDGET})\b")
_AFTER_WORDS = re.compile(rf"^{_AFTER}$")


def widget_key(name: str) -> str | None:
    for key, aliases in WIDGET_ALIASES.items():
        if name in aliases:
            return key
    return None


def parse(text: str) -> tuple[str | None, str | None]:
    """Return ``(moved widget, position)`` named in the text, each or both None.

    Raises NoSuchArea when the text asks for a sidebar or another area the
    overview does not have.
    """
    lowered = " ".join(text.lower().split())
    if _NO_SUCH_AREA.search(lowered):
        raise NoSuchArea()

    relative = _RELATIVE.search(lowered)
    subject_text = lowered[: relative.start()] if relative else lowered
    subject = _ANY_WIDGET.search(subject_text)
    moved = widget_key(subject.group("widget")) if subject else None

    if relative:
        anchor = widget_key(relative.group("widget"))
        side = "after" if _AFTER_WORDS.match(relative.group("where")) else "before"
        if anchor and anchor != moved:
            return moved, f"{side}:{anchor}"

    if _BOTTOM.search(subject_text):
        return moved, "bottom"
    if _TOP.search(subject_text):
        return moved, "top"
    return moved, None


def destinations() -> list[str]:
    """Every position, for the language model's list of destinations."""
    positions = ["top", "bottom"]
    for key in WIDGET_ALIASES:
        positions += [f"before:{key}", f"after:{key}"]
    return positions


def place(
    decision: RouteDecision,
    raw_text: str,
    capabilities: Sequence[Capability],
) -> RouteDecision:
    """Add the requested position to an approved widget move.

    A request for an area the overview lacks becomes a fallback that explains
    where widgets can go, and nothing is stored.
    """
    capability = decision.capability
    if (
        decision.status != "ok"
        or capability is None
        or capability.ui_change.get("action") != MOVE_ACTION
    ):
        return decision

    model_destination = decision.intent.get("destination")
    try:
        moved, position = parse(raw_text)
        if position is None and model_destination in _NO_SUCH_AREA_DESTINATIONS:
            raise NoSuchArea()
    except NoSuchArea:
        return RouteDecision(
            status="fallback",
            intent=decision.intent,
            capability=None,
            message=NO_SUCH_AREA_MESSAGE,
        )

    if position is None and isinstance(model_destination, str):
        if POSITION_PATTERN.match(model_destination):
            position = model_destination

    if position is None and _VAGUE.search(" ".join(raw_text.lower().split())):
        # "Somewhere else" names no place; guessing the top would surprise.
        question = WHERE_QUESTION.format(
            widget=capability.name.removeprefix("Move the ")
        )
        return RouteDecision(
            status="fallback",
            intent={
                **decision.intent,
                "action": "clarify",
                "clarification_question": question,
            },
            capability=None,
            message=question,
        )

    # "move news below members" can retrieve the members move; the widget
    # named before "below" is the one that moves.
    intent = decision.intent
    if moved and moved != capability.ui_change.get("target"):
        named = _move_capability(capabilities, moved)
        # Only swap to a move the governance gates already cleared.
        if named and set(named.required_permissions) == set(
            capability.required_permissions
        ):
            capability = named
            intent = {**intent, "target_capability_id": named.capability_id}

    target = capability.ui_change.get("target")
    if position is None or position.endswith(f":{target}"):
        position = "top"

    placed = capability.model_copy(
        update={"ui_change": {**capability.ui_change, "value": position}}
    )
    if not validate_diff(placed.ui_change).passed:
        return decision
    return decision.model_copy(
        update={"capability": placed, "intent": intent, "message": placed.name}
    )


def _move_capability(
    capabilities: Sequence[Capability], widget: str
) -> Capability | None:
    return next(
        (
            capability
            for capability in capabilities
            if capability.ui_change.get("action") == MOVE_ACTION
            and capability.ui_change.get("target") == widget
        ),
        None,
    )
