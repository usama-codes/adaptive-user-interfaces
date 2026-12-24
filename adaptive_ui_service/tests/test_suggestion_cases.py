# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""The suggestion cases (T7.6) name things a component can read."""

import json
from datetime import date
from pathlib import Path

import pytest

from adaptive_ui_service.app.models.component_spec import OPERATORS, SOURCES

CASES_PATH = Path(__file__).parents[2] / "docs" / "evaluation" / "suggestion_cases.json"
CORPUS = json.loads(CASES_PATH.read_text(encoding="utf-8"))
WORK_PACKAGES = SOURCES["work_packages"]


def test_the_corpus_has_suggestions_and_refusals() -> None:
    cases = CORPUS["cases"]

    assert len(cases) >= 10
    assert len({case["id"] for case in cases}) == len(cases)
    assert {case["expected"] is None for case in cases} == {True, False}
    assert any(case["suggestions_stopped"] for case in cases)


@pytest.mark.parametrize("case", CORPUS["cases"], ids=lambda case: case["id"])
def test_a_case_uses_known_names(case: dict) -> None:
    assert case["permission_profile"] in CORPUS["permission_profiles"]
    views = [
        {**visit, "fields": visit["columns_added"]}
        for visit in case["visits"]
        if date.fromisoformat(visit["day"])
    ]
    if case["expected"] is not None:
        assert case["expected"]["source"] == "work_packages"
        views.append(case["expected"])
    for view in views:
        assert {item["field"] for item in view["filters"]} <= set(WORK_PACKAGES.filters)
        assert {item["operator"] for item in view["filters"]} <= set(OPERATORS)
        assert set(view["fields"]) <= set(WORK_PACKAGES.fields)
        assert view["group_by"] is None or view["group_by"] in WORK_PACKAGES.groupable
        assert view["sort"] is None or view["sort"]["field"] in WORK_PACKAGES.sorts


@pytest.mark.parametrize(
    "case",
    [case for case in CORPUS["cases"] if case["expected"]],
    ids=lambda case: case["id"],
)
def test_an_expected_view_was_used_on_enough_days(case: dict) -> None:
    def view(item: dict, fields: str) -> tuple:
        filters = sorted(json.dumps(entry) for entry in item["filters"])
        return filters, item["sort"], item["group_by"], sorted(item[fields])

    wanted = view(case["expected"], "fields")
    days = {
        visit["day"]
        for visit in case["visits"]
        if view(visit, "columns_added") == wanted
    }

    assert len(days) >= CORPUS["min_days"]
