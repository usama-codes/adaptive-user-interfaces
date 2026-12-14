# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""The time scale and period of a work-over-time chart change (T5.7).

The manifest has one date-range capability, stored with `last_30_days`, and one
capability per time scale. The value the user asked for is read from the request
text, so it also works on the fast path, where no language model runs; the
model's destination is used only when the text names none. Steps of a composite
are filled the same way.
"""

from __future__ import annotations

import re
from typing import Any

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services.governance_service import (
    COMPOSITE_ACTION,
    validate_diff,
)
from adaptive_ui_service.app.services.router import RouteDecision

GROUPING_ACTION = "set_grouping"
DATE_RANGE_ACTION = "set_date_range"

GROUPINGS = ("day", "week", "month")
DATE_PRESETS = (
    "last_7_days",
    "last_14_days",
    "last_30_days",
    "last_90_days",
    "this_week",
    "this_month",
    "last_month",
    "this_quarter",
    "last_quarter",
    "this_year",
    "next_30_days",
    "next_90_days",
)

# "by week instead of month": the scale after "instead of" is the old one.
_INSTEAD = re.compile(r"\b(instead of|rather than|not)\s+(by\s+|the\s+)?\w+")

_GROUPING_PATTERNS = (
    ("day", re.compile(r"\b(daily|day by day|by days?|per day|each day|into days)\b")),
    (
        "week",
        re.compile(
            r"\b(weekly|week by week|by weeks?|per week|each week|into weeks)\b"
        ),
    ),
    (
        "month",
        re.compile(
            r"\b(monthly|month by month|by months?|per month|each month|into months)\b"
        ),
    ),
)

_NUMBERS = {
    "one": 1,
    "a": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "six": 6,
    "seven": 7,
    "twelve": 12,
    "fourteen": 14,
    "thirty": 30,
    "ninety": 90,
}
_COUNT = r"(?P<count>\d{1,3}|" + "|".join(_NUMBERS) + r")"
_RECENT = re.compile(
    rf"\b(last|past|previous|recent)\s+(?:{_COUNT}\s+)?(?P<unit>days?|weeks?|months?|"
    r"quarters?|years?|fortnight)\b"
)
_NEXT = re.compile(
    rf"\b(next|coming|upcoming)\s+(?:{_COUNT}\s+)?(?P<unit>days?|weeks?|months?)\b"
)
_THIS = re.compile(r"\b(this|current)\s+(?P<unit>week|month|quarter|year)\b")
_ISO_DATE = r"\d{4}-\d{2}-\d{2}"
_EXPLICIT = re.compile(
    rf"\b(?:from|between)\s+(?P<from>{_ISO_DATE})\s+(?:to|until|and|-)\s+(?P<to>{_ISO_DATE})\b"
)

_PRESET_BY_DAYS = {
    7: "last_7_days",
    14: "last_14_days",
    30: "last_30_days",
    90: "last_90_days",
}
_NEXT_BY_DAYS = {30: "next_30_days", 90: "next_90_days"}
_DAYS_PER_UNIT = {"day": 1, "week": 7, "fortnight": 14, "month": 30, "quarter": 90}


def _count(match: re.Match[str]) -> int | None:
    raw = match.group("count")
    if raw is None:
        return None
    return int(raw) if raw.isdigit() else _NUMBERS[raw]


def _unit(match: re.Match[str]) -> str:
    return match.group("unit").rstrip("s")


def _normalized(text: str) -> str:
    return " ".join(text.lower().replace("-", " ").split())


def parse_grouping(text: str) -> str | None:
    lowered = _INSTEAD.sub(" ", _normalized(text))
    found = [value for value, pattern in _GROUPING_PATTERNS if pattern.search(lowered)]
    return found[0] if len(found) == 1 else None


def parse_date_range(text: str) -> str | dict[str, str] | None:
    """A preset, ``{"from", "to"}`` for two ISO dates, or None.

    Without a number, "last month" and "last quarter" are the calendar periods,
    while "past month" is the last 30 days. A length with no preset ("last 3
    weeks") is None, so the stored default stays.
    """
    explicit = _EXPLICIT.search(text.lower())
    if explicit and explicit.group("from") <= explicit.group("to"):
        return {"from": explicit.group("from"), "to": explicit.group("to")}

    lowered = _normalized(text)
    this = _THIS.search(lowered)
    if this:
        return f"this_{this.group('unit')}"

    recent = _RECENT.search(lowered)
    if recent:
        unit, count = _unit(recent), _count(recent)
        if count is None and recent.group(1) == "recent":
            return None
        if count is None and recent.group(1) in ("last", "previous"):
            if unit in ("month", "quarter"):
                return f"last_{unit}"
        if unit == "year":
            return None
        days = (count or 1) * _DAYS_PER_UNIT[unit]
        return _PRESET_BY_DAYS.get(days)

    upcoming = _NEXT.search(lowered)
    if upcoming:
        days = (_count(upcoming) or 1) * _DAYS_PER_UNIT[_unit(upcoming)]
        return _NEXT_BY_DAYS.get(days)
    return None


def _value_from_destination(action: str, destination: Any) -> Any:
    if action == GROUPING_ACTION and destination in GROUPINGS:
        return destination
    if action == DATE_RANGE_ACTION and destination in DATE_PRESETS:
        return destination
    return None


def _fill_change(change: dict[str, Any], text: str, destination: Any) -> dict[str, Any]:
    action = change.get("action")
    if action == GROUPING_ACTION:
        value = parse_grouping(text)
    elif action == DATE_RANGE_ACTION:
        value = parse_date_range(text)
    else:
        return change
    if value is None:
        value = _value_from_destination(action, destination)
    if value is None or value == change.get("value"):
        return change
    return {**change, "value": value}


def fill(decision: RouteDecision, raw_text: str) -> RouteDecision:
    """Put the requested scale or period into an approved chart change.

    The action and target do not change, so the permissions governance checked
    still hold. A value the diff schema rejects leaves the decision as it was.
    """
    capability = decision.capability
    if decision.status != "ok" or capability is None:
        return decision

    change = capability.ui_change
    destination = decision.intent.get("destination")
    if change.get("action") == COMPOSITE_ACTION and isinstance(
        change.get("value"), list
    ):
        # The model's destination belongs to one change, not to every step.
        steps = [_fill_change(step, raw_text, None) for step in change["value"]]
        filled = {**change, "value": steps}
    else:
        filled = _fill_change(change, raw_text, destination)

    if filled == change or not validate_diff(filled).passed:
        return decision
    updated: Capability = capability.model_copy(update={"ui_change": filled})
    return decision.model_copy(update={"capability": updated})


def destinations() -> list[str]:
    """Scales and periods, for the language model's list of destinations."""
    return [*GROUPINGS, *DATE_PRESETS]
