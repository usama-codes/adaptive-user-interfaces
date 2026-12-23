# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Check study recorder exports for completeness and tabulate them (T5.6).

Reads the files the recorder's *Export* button downloads
(``study-<participant>-<condition>.json``, see ``widget/study-recorder.js``) and,
optionally, a SUS sheet. It reports every problem that would make a session
unusable and prints the per-task table of ``docs/evaluation/pilot-notes.md``.
Exits with 1 when there is a problem. See ``docs/evaluation/user-study.md``.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

TASKS = ("P", "T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8")
CONDITIONS = {"baseline": "Plain", "assistant": "Assistant"}
TASK_SETS = ("A", "B")
OUTCOMES = ("completed", "failed")
# proposed: a new component, shown but not added yet.
# not_applied: approved, but the widget could not show it and rolled it back.
ASSISTANT_RESULTS = (
    "ok",
    "proposed",
    "not_applied",
    "fallback",
    "rejected",
    "error",
    "invalid",
)
COUNTS = ("clicks", "assistantClicks", "messages", "pageLoads")
FIELDS = {
    "participant",
    "condition",
    "taskSet",
    "task",
    "outcome",
    "startedAt",
    "durationMs",
    "results",
    *COUNTS,
}
PARTICIPANT = re.compile(r"^(P\d{2}|PILOT)$")
TASK_LIMIT_MS = 4 * 60 * 1000
# The facilitator presses Done or Failed by hand, a little after the limit.
LIMIT_GRACE_MS = 15 * 1000
SUS_ITEMS = tuple(f"q{number}" for number in range(1, 11))


@dataclass
class Check:
    records: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _where(record: dict, index: int, source: str) -> str:
    return (
        f"{source} record {index + 1} "
        f"({record.get('participant')}, {record.get('condition')}, "
        f"{record.get('task')})"
    )


def _record_problems(record: object) -> list[str]:
    if not isinstance(record, dict):
        return ["is not an object"]
    problems = []
    if set(record) != FIELDS:
        missing = sorted(FIELDS - set(record))
        extra = sorted(set(record) - FIELDS)
        if missing:
            problems.append(f"missing {', '.join(missing)}")
        if extra:
            problems.append(f"unexpected {', '.join(extra)}")
    if not PARTICIPANT.match(str(record.get("participant", ""))):
        problems.append("participant is not P<nn> or PILOT")
    if record.get("condition") not in CONDITIONS:
        problems.append("condition is not baseline or assistant")
    if record.get("taskSet") not in TASK_SETS:
        problems.append("task set is not A or B")
    if record.get("task") not in TASKS:
        problems.append("task is not P or T1-T8")
    if record.get("outcome") not in OUTCOMES:
        problems.append("outcome is not completed or failed")
    duration = record.get("durationMs")
    if not isinstance(duration, int) or isinstance(duration, bool) or duration <= 0:
        problems.append("durationMs is not a positive whole number")
    for name in COUNTS:
        value = record.get(name)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            problems.append(f"{name} is not a count")
    results = record.get("results")
    if not isinstance(results, dict) or not all(
        isinstance(count, int) and count >= 0 for count in results.values()
    ):
        problems.append("results is not a map of counts")
    return problems


def _record_warnings(record: dict) -> list[str]:
    warnings = []
    if record["condition"] == "baseline" and (
        record["messages"] or record["assistantClicks"] or record["results"]
    ):
        warnings.append("assistant activity recorded in the plain condition")
    if record["condition"] == "assistant" and (
        sum(record["results"].values()) > record["messages"]
    ):
        warnings.append("more assistant results than messages")
    unknown = set(record["results"]) - set(ASSISTANT_RESULTS)
    if unknown:
        warnings.append(f"unknown assistant results {', '.join(sorted(unknown))}")
    if record["outcome"] == "completed" and (
        record["durationMs"] > TASK_LIMIT_MS + LIMIT_GRACE_MS
    ):
        warnings.append("completed after the 4-minute limit; should be failed")
    if record["clicks"] < record["assistantClicks"]:
        warnings.append("fewer clicks than assistant clicks")
    return warnings


def check_records(sources: dict[str, object]) -> Check:
    """`sources` maps a file name to its parsed JSON."""
    check = Check()
    for source, content in sources.items():
        if not isinstance(content, list):
            check.problems.append(f"{source}: not a list of records")
            continue
        for index, record in enumerate(content):
            problems = _record_problems(record)
            where = _where(record if isinstance(record, dict) else {}, index, source)
            check.problems.extend(f"{where}: {problem}" for problem in problems)
            if problems:
                continue
            check.warnings.extend(
                f"{where}: {warning}" for warning in _record_warnings(record)
            )
            check.records.append(record)

    sessions: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for record in check.records:
        sessions[(record["participant"], record["condition"])].append(record)

    for (participant, condition), records in sorted(sessions.items()):
        label = f"{participant} {CONDITIONS[condition]}"
        tasks = Counter(record["task"] for record in records)
        missing = [task for task in TASKS if task not in tasks]
        if missing:
            check.problems.append(f"{label}: no record for {', '.join(missing)}")
        repeated = sorted(task for task, count in tasks.items() if count > 1)
        if repeated:
            check.problems.append(
                f"{label}: more than one record for {', '.join(repeated)}"
            )
        sets = {record["taskSet"] for record in records}
        if len(sets) > 1:
            check.problems.append(f"{label}: both task sets recorded")

    participants = {participant for participant, _condition in sessions}
    for participant in sorted(participants):
        conditions = {
            condition: {
                record["taskSet"] for record in sessions[(participant, condition)]
            }
            for condition in CONDITIONS
            if (participant, condition) in sessions
        }
        if len(conditions) < len(CONDITIONS):
            missing = [CONDITIONS[c] for c in CONDITIONS if c not in conditions]
            check.problems.append(
                f"{participant}: no {' or '.join(missing)} condition exported"
            )
        elif conditions["baseline"] == conditions["assistant"]:
            check.problems.append(
                f"{participant}: the same task set in both conditions"
            )
    return check


def score_sus(answers: dict[str, str]) -> tuple[float, list[str]]:
    """Brooke (1996): odd items give score - 1, even items 5 - score, sum x 2.5.
    An unanswered item counts as 3 and is reported."""
    total = 0
    unanswered = []
    for number, item in enumerate(SUS_ITEMS, start=1):
        value = (answers.get(item) or "").strip()
        if not value:
            unanswered.append(item)
            score = 3
        else:
            score = int(value)
            if not 1 <= score <= 5:
                raise ValueError(f"{item} must be 1-5, not {score}")
        total += score - 1 if number % 2 else 5 - score
    return total * 2.5, unanswered


def read_sus(path: Path) -> tuple[dict[tuple[str, str], float], list[str]]:
    """A CSV with participant, condition (baseline/assistant) and q1-q10."""
    scores: dict[tuple[str, str], float] = {}
    notes = []
    with path.open(newline="", encoding="utf-8") as sheet:
        for row in csv.DictReader(sheet):
            key = (row["participant"].strip(), row["condition"].strip())
            score, unanswered = score_sus(row)
            scores[key] = score
            if unanswered:
                notes.append(
                    f"{key[0]} {CONDITIONS.get(key[1], key[1])}: "
                    f"{', '.join(unanswered)} unanswered, counted as 3"
                )
    return scores, notes


def task_table(records: list[dict]) -> str:
    """The *Results per task* table of pilot-notes.md, one row per record."""
    order = {task: index for index, task in enumerate(TASKS)}
    lines = [
        "| Condition | Task | Outcome | Time (s) | Clicks | Messages "
        "| Assistant outcomes | Notes |",
        "|---|---|---|---:|---:|---:|---|---|",
    ]
    for record in sorted(
        records,
        key=lambda r: (r["participant"], r["startedAt"], order[r["task"]]),
    ):
        plain = record["condition"] == "baseline"
        outcomes = ", ".join(
            f"{result} {count}" for result, count in sorted(record["results"].items())
        )
        lines.append(
            f"| {CONDITIONS[record['condition']]} ({record['taskSet']}) "
            f"| {record['task']} | {record['outcome']} "
            f"| {record['durationMs'] / 1000:.1f} | {record['clicks']} "
            f"| {'—' if plain else record['messages']} "
            f"| {'—' if plain else outcomes or 'none'} | |"
        )
    return "\n".join(lines)


def load_sources(paths: list[Path]) -> dict[str, object]:
    sources: dict[str, object] = {}
    for path in paths:
        try:
            sources[path.name] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            sources[path.name] = error
    return sources


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("exports", nargs="+", type=Path, help="recorder JSON files")
    parser.add_argument("--sus", type=Path, help="SUS sheet as CSV")
    arguments = parser.parse_args(argv)

    sources = load_sources(arguments.exports)
    unreadable = [
        f"{name}: cannot be read ({content})"
        for name, content in sources.items()
        if isinstance(content, Exception)
    ]
    check = check_records(
        {name: c for name, c in sources.items() if not isinstance(c, Exception)}
    )
    problems = unreadable + check.problems

    print(task_table(check.records))
    if arguments.sus:
        scores, notes = read_sus(arguments.sus)
        print("\n| Participant | Plain SUS | Assistant SUS |\n|---|---:|---:|")
        for participant in sorted({key[0] for key in scores}):
            plain = scores.get((participant, "baseline"))
            assistant = scores.get((participant, "assistant"))
            print(
                f"| {participant} | {'' if plain is None else plain} "
                f"| {'' if assistant is None else assistant} |"
            )
        check.warnings.extend(notes)

    print(f"\n{len(check.records)} records from {len(sources)} files.")
    for warning in check.warnings:
        print(f"WARNING {warning}")
    for problem in problems:
        print(f"PROBLEM {problem}")
    if problems:
        print("Incomplete: fix or re-run these before the data is used.")
        return 1
    print("Complete: every condition has P and T1-T8 once.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
