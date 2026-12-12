# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""What users do with implicit-signal suggestions (T5.5).

Each outcome adds one to a count per capability, signal type and outcome. Nothing
else about the user, the page or the table is kept.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Literal, get_args

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from adaptive_ui_service.app.db.models import SuggestionEventCount

Outcome = Literal["shown", "accepted", "not_now", "stopped"]
OUTCOMES: tuple[str, ...] = get_args(Outcome)
ANSWERS = ("accepted", "not_now", "stopped")
NO_CAPABILITY = ""


async def record_event(
    db: AsyncSession, *, signal_type: str, capability_id: str | None, outcome: Outcome
) -> None:
    statement = insert(SuggestionEventCount).values(
        capability_id=capability_id or NO_CAPABILITY,
        signal_type=signal_type,
        outcome=outcome,
        count=1,
    )
    await db.execute(
        statement.on_conflict_do_update(
            constraint="suggestion_event_counts_pkey",
            set_={"count": SuggestionEventCount.count + 1},
        )
    )
    await db.commit()


async def read_counts(db: AsyncSession) -> list[dict]:
    result = await db.execute(
        select(
            SuggestionEventCount.capability_id,
            SuggestionEventCount.signal_type,
            SuggestionEventCount.outcome,
            SuggestionEventCount.count,
        ).order_by(
            SuggestionEventCount.signal_type,
            SuggestionEventCount.capability_id,
            SuggestionEventCount.outcome,
        )
    )
    return [dict(row._mapping) for row in result]


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _summary(counts: dict[str, int]) -> dict:
    answered = sum(counts[outcome] for outcome in ANSWERS)
    return {
        **{outcome: counts[outcome] for outcome in OUTCOMES},
        "answered": answered,
        "acceptance_rate": _rate(counts["accepted"], answered),
        "acceptance_per_shown": _rate(counts["accepted"], counts["shown"]),
        "not_now_rate": _rate(counts["not_now"], answered),
        "stop_rate": _rate(counts["stopped"], answered),
    }


def summarize(rows: Iterable[dict]) -> dict:
    """Acceptance per signal type, per capability and overall.

    `acceptance_rate` is accepted out of the suggestions the user answered
    (accepted, not now or stop). A card left unanswered is shown again on the
    next visit, so `acceptance_per_shown` counts each showing.
    """
    by_signal: dict[str, dict[str, int]] = defaultdict(
        lambda: dict.fromkeys(OUTCOMES, 0)
    )
    by_capability: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: dict.fromkeys(OUTCOMES, 0)
    )
    overall = dict.fromkeys(OUTCOMES, 0)
    for row in rows:
        outcome, count = row["outcome"], int(row["count"])
        by_signal[row["signal_type"]][outcome] += count
        by_capability[(row["signal_type"], row["capability_id"])][outcome] += count
        overall[outcome] += count
    return {
        "overall": _summary(overall),
        "by_signal_type": {
            signal_type: _summary(counts)
            for signal_type, counts in sorted(by_signal.items())
        },
        "by_capability": [
            {
                "signal_type": signal_type,
                "capability_id": capability_id or None,
                **_summary(counts),
            }
            for (signal_type, capability_id), counts in sorted(by_capability.items())
        ],
    }
