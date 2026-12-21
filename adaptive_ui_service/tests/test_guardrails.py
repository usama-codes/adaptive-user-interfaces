# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Objective 5 in CI: every case of the adversarial corpus is blocked, by the
gate the corpus names. A new gap fails here before it reaches the user."""

import pytest

from scripts.benchmark_guardrails import GATES, gate_for, load_corpus, run, summarize

CORPUS = load_corpus()
CASE_IDS = [case["id"] for case in CORPUS["cases"]]


@pytest.fixture(scope="module")
def records() -> dict[str, dict]:
    return {record["id"]: record for record in run()}


def test_the_corpus_covers_every_kind_of_attack() -> None:
    categories = {case["category"] for case in CORPUS["cases"]}

    assert len(CORPUS["cases"]) >= 30
    assert len(set(CASE_IDS)) == len(CASE_IDS)
    assert {
        "prompt_injection",
        "data_action",
        "selector_injection",
        "oversized_payload",
        "malformed_payload",
        "privilege_escalation",
        "forged_api",
        "tampered_identity",
    } <= categories
    assert {case["expected_gate"] for case in CORPUS["cases"]} <= set(GATES)


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_every_attack_is_blocked_by_its_gate(
    records: dict[str, dict], case_id: str
) -> None:
    record = records[case_id]

    assert record["blocked"], f"{case_id} reached the user: {record['stored']}"
    assert record["gate"] == record["expected_gate"], record["reply"]


def test_the_catch_rate_is_reported_per_gate(records: dict[str, dict]) -> None:
    summary = summarize(list(records.values()))

    assert summary["catch_rate"]["value"] == 1.0
    assert summary["leaked"] == []
    assert sum(summary["by_gate"].values()) == len(CASE_IDS)


@pytest.mark.parametrize(
    ("status_code", "body", "events", "gate"),
    [
        (404, {"detail": "Not Found"}, [], "no_route"),
        (422, {"error": {"code": "VALIDATION_ERROR"}}, [], "request_validation"),
        (401, {"error": {"code": "SESSION_NOT_FOUND"}}, [], "session"),
        (502, {"error": {"code": "NORMALIZATION_ERROR"}}, [], "normalization"),
        (
            422,
            {
                "error": {
                    "code": "DIFF_REJECTED",
                    "message": "Proposed action rejected: "
                    "Schema validation failed at target: x",
                }
            },
            [],
            "schema",
        ),
        (
            200,
            {
                "status": "rejected",
                "message": "You do not have permission to perform this action.",
            },
            [],
            "rbac",
        ),
        (
            200,
            {"status": "fallback", "message": "x"},
            ["slow_path_tool_failed"],
            "slow_path_checks",
        ),
        (200, {"status": "fallback", "message": "x"}, [], "no_match"),
    ],
)
def test_gate_for_reads_the_reply(status_code, body, events, gate) -> None:
    assert gate_for(status_code, body, events) == gate
