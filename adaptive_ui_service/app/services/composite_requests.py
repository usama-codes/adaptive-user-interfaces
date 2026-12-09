"""Spot requests that ask for several changes at once.

Retrieval scores a request as a whole, so "show my overdue tasks sorted by due
date" can match one of its parts well enough to apply only that part. When the
request's clauses each match a different change, or it asks for a whole view or
mode, it goes to the slow path, which can compose the changes into one.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence

from adaptive_ui_service.app.models.retrieval import ScoredCapability
from adaptive_ui_service.app.services.slow_path_service import COMPOSABLE_ACTIONS

CLAUSE_SEPARATOR = re.compile(
    r"\s*(?:[,;:]|\band then\b|\bthen\b|\band\b|\bplus\b|\bwith\b|\balso\b)\s*"
    r"|\s+(?=(?:sorted|sort|ordered|order|grouped|group) by\b)"
)
# A named view or mode, such as "focus mode", "a triage view" or "a view for ...".
NAMED_VIEW = re.compile(r"\b([a-z]+) (?:mode|view|layout)\b")
VIEW_FOR = re.compile(r"\bview (?:for|of|with)\b")
NOT_A_VIEW_NAME = frozenset(
    {
        "a", "an", "the", "this", "that", "my", "current", "default", "same", "package",
        "packages", "list", "gantt", "board", "kanban", "calendar", "table", "timeline",
        "tree", "card", "split", "full", "overview",
    }
)  # fmt: skip
MIN_CLAUSE_WORDS = 2
MIN_CLAUSE_SCORE = 0.55


def clauses(text: str) -> list[str]:
    parts = CLAUSE_SEPARATOR.split(" ".join(text.lower().split()))
    return [part for part in parts if len(part.split()) >= MIN_CLAUSE_WORDS]


def _change_key(candidate: ScoredCapability) -> str:
    ui_change = candidate.capability.ui_change
    key = {"action": ui_change.get("action"), "target": ui_change.get("target")}
    # Every query change has the same target; its value tells them apart.
    if ui_change.get("action") == "set_query":
        key["value"] = ui_change.get("value")
    return json.dumps(key, sort_keys=True)


def names_a_view(text: str) -> bool:
    lowered = " ".join(text.lower().split())
    if VIEW_FOR.search(lowered):
        return True
    return any(
        match.group(1) not in NOT_A_VIEW_NAME for match in NAMED_VIEW.finditer(lowered)
    )


def looks_composite(
    text: str,
    retrieve: Callable[[str], Sequence[ScoredCapability]],
) -> bool:
    """True when the request names a view of its own, or two or more different
    changes that a composite can hold."""
    if names_a_view(text):
        return True

    parts = clauses(text)
    if len(parts) < 2:
        return False

    changes: set[str] = set()
    for part in parts:
        candidates = retrieve(part)
        if not candidates or candidates[0].score < MIN_CLAUSE_SCORE:
            continue
        if candidates[0].capability.ui_change.get("action") in COMPOSABLE_ACTIONS:
            changes.add(_change_key(candidates[0]))
    return len(changes) >= 2
