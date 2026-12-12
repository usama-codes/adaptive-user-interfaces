# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import json
from pathlib import Path

import pytest

from scripts import check_study_records as study

TASKS = study.TASKS


def _record(task: str, condition: str = "baseline", task_set: str = "A", **fields):
    record = {
        "participant": "PILOT",
        "condition": condition,
        "taskSet": task_set,
        "task": task,
        "outcome": "completed",
        "startedAt": f"2026-12-20T10:{TASKS.index(task):02d}:00.000Z",
        "durationMs": 30_000,
        "clicks": 6,
        "assistantClicks": 0,
        "messages": 0,
        "pageLoads": 1,
        "results": {},
    }
    if condition == "assistant":
        record.update(assistantClicks=1, messages=1, results={"ok": 1})
        record["startedAt"] = record["startedAt"].replace("T10:", "T11:")
    record.update(fields)
    return record


def _session(condition: str = "baseline", task_set: str = "A") -> list[dict]:
    return [_record(task, condition, task_set) for task in TASKS]


def _pilot() -> dict[str, list[dict]]:
    return {
        "study-PILOT-baseline.json": _session("baseline", "A"),
        "study-PILOT-assistant.json": _session("assistant", "B"),
    }


def test_a_complete_pilot_has_no_problems() -> None:
    check = study.check_records(_pilot())

    assert check.problems == []
    assert check.warnings == []
    assert len(check.records) == 18


def test_a_missing_task_is_a_problem() -> None:
    sources = _pilot()
    sources["study-PILOT-baseline.json"] = [
        record
        for record in sources["study-PILOT-baseline.json"]
        if record["task"] != "T4"
    ]

    assert study.check_records(sources).problems == ["PILOT Plain: no record for T4"]


def test_a_task_recorded_twice_is_a_problem() -> None:
    sources = _pilot()
    sources["study-PILOT-assistant.json"].append(_record("T7", "assistant", "B"))

    assert study.check_records(sources).problems == [
        "PILOT Assistant: more than one record for T7"
    ]


def test_a_missing_condition_and_a_repeated_set_are_problems() -> None:
    missing = study.check_records({"a.json": _session("baseline", "A")})
    same_set = study.check_records(
        {"a.json": _session("baseline", "A"), "b.json": _session("assistant", "A")}
    )

    assert missing.problems == ["PILOT: no Assistant condition exported"]
    assert same_set.problems == ["PILOT: the same task set in both conditions"]


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"participant": "Alice"}, "participant is not P<nn> or PILOT"),
        ({"outcome": "done"}, "outcome is not completed or failed"),
        ({"durationMs": 0}, "durationMs is not a positive whole number"),
        ({"clicks": -1}, "clicks is not a count"),
        ({"pageLoads": "2"}, "pageLoads is not a count"),
        ({"results": {"ok": "1"}}, "results is not a map of counts"),
        ({"chat": "hide priority"}, "unexpected chat"),
    ],
)
def test_a_malformed_record_is_a_problem(change: dict, problem: str) -> None:
    sources = _pilot()
    sources["study-PILOT-baseline.json"][1].update(change)

    problems = study.check_records(sources).problems

    assert any(problem in found for found in problems), problems


def test_a_record_without_a_field_is_a_problem() -> None:
    sources = _pilot()
    del sources["study-PILOT-baseline.json"][2]["durationMs"]

    assert any(
        "missing durationMs" in found for found in study.check_records(sources).problems
    )


@pytest.mark.parametrize(
    ("condition", "task_set", "change", "warning"),
    [
        ("baseline", "A", {"messages": 1}, "assistant activity recorded in the plain"),
        ("assistant", "B", {"results": {"ok": 2}}, "more assistant results than"),
        (
            "assistant",
            "B",
            {"results": {"maybe": 1}},
            "unknown assistant results maybe",
        ),
        ("baseline", "A", {"durationMs": 300_000}, "completed after the 4-minute"),
    ],
)
def test_suspicious_records_are_warned_about(
    condition: str, task_set: str, change: dict, warning: str
) -> None:
    sources = _pilot()
    sources[f"study-PILOT-{condition}.json"][3].update(change)

    check = study.check_records(sources)

    assert check.problems == []
    assert any(warning in found for found in check.warnings), check.warnings


def test_a_failed_task_over_the_limit_is_fine() -> None:
    sources = _pilot()
    sources["study-PILOT-baseline.json"][5].update(outcome="failed", durationMs=240_500)

    assert study.check_records(sources).warnings == []


def test_the_task_table_matches_the_pilot_notes() -> None:
    sources = _pilot()
    sources["study-PILOT-assistant.json"][8]["results"] = {"ok": 1, "fallback": 1}
    sources["study-PILOT-assistant.json"][8]["messages"] = 2

    lines = study.task_table(study.check_records(sources).records).splitlines()

    assert lines[0].startswith("| Condition | Task | Outcome | Time (s) | Clicks")
    assert lines[2] == "| Plain (A) | P | completed | 30.0 | 6 | — | — | |"
    assert lines[-1] == (
        "| Assistant (B) | T8 | completed | 30.0 | 6 | 2 | fallback 1, ok 1 | |"
    )
    assert len(lines) == 2 + 18


@pytest.mark.parametrize(
    ("answers", "score", "unanswered"),
    [
        (
            {
                item: "5" if i % 2 == 0 else "1"
                for i, item in enumerate(study.SUS_ITEMS)
            },
            100.0,
            [],
        ),
        (
            {
                item: "1" if i % 2 == 0 else "5"
                for i, item in enumerate(study.SUS_ITEMS)
            },
            0.0,
            [],
        ),
        ({item: "3" for item in study.SUS_ITEMS}, 50.0, []),
        ({"q1": "4", "q2": "2"}, 55.0, [f"q{n}" for n in range(3, 11)]),
    ],
    ids=["best", "worst", "neutral", "unanswered"],
)
def test_sus_is_scored_as_in_brooke(answers, score, unanswered) -> None:
    assert study.score_sus(answers) == (score, unanswered)


def test_a_sus_answer_out_of_range_is_refused() -> None:
    with pytest.raises(ValueError):
        study.score_sus({"q1": "6"})


def test_the_script_reports_a_complete_pilot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = []
    for name, records in _pilot().items():
        path = tmp_path / name
        path.write_text(json.dumps(records), encoding="utf-8")
        paths.append(str(path))
    sus = tmp_path / "sus.csv"
    sus.write_text(
        "participant,condition," + ",".join(study.SUS_ITEMS) + "\n"
        "PILOT,baseline," + ",".join(["3"] * 10) + "\n"
        "PILOT,assistant,4,2,4,2,4,2,4,2,4,\n",
        encoding="utf-8",
    )

    assert study.main([*paths, "--sus", str(sus)]) == 0

    out = capsys.readouterr().out
    assert "| PILOT | 50.0 | 72.5 |" in out
    assert "WARNING PILOT Assistant: q10 unanswered, counted as 3" in out
    assert "Complete: every condition has P and T1-T8 once." in out


def test_the_script_fails_on_an_incomplete_or_unreadable_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = tmp_path / "study-P01-baseline.json"
    broken.write_text("{not json", encoding="utf-8")
    partial = tmp_path / "study-PILOT-baseline.json"
    partial.write_text(json.dumps(_session()[:3]), encoding="utf-8")

    assert study.main([str(broken), str(partial)]) == 1

    out = capsys.readouterr().out
    assert "PROBLEM study-P01-baseline.json: cannot be read" in out
    assert "PROBLEM PILOT Plain: no record for T3, T4, T5, T6, T7, T8" in out
    assert "Incomplete" in out
