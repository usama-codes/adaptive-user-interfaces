# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import copy
import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from adaptive_ui_service.app.models import component_spec
from adaptive_ui_service.app.services.governance_service import (
    run_governance_gates,
    validate_component_spec,
)
from adaptive_ui_service.app.services.widget_support import change_applies

EXAMPLES_DIR = Path(__file__).parents[1] / "schemas" / "component_examples"
EXAMPLES = {
    path.stem: json.loads(path.read_text(encoding="utf-8"))
    for path in sorted(EXAMPLES_DIR.glob("*.json"))
}


def example(name: str = "my-open-tasks") -> dict[str, Any]:
    return copy.deepcopy(EXAMPLES[name])


def rejected(spec: dict[str, Any]) -> str:
    result = validate_component_spec(spec)
    assert result.passed is False
    return result.reason


def test_committed_schema_matches_the_generator() -> None:
    assert (
        component_spec.SCHEMA_PATH.read_text(encoding="utf-8")
        == component_spec.schema_text()
    ), "Regenerate: python -m adaptive_ui_service.app.models.component_spec"


@pytest.mark.parametrize("name", sorted(EXAMPLES))
def test_every_example_is_valid(name: str) -> None:
    result = validate_component_spec(EXAMPLES[name])

    assert result.passed is True, result.reason
    assert EXAMPLES[name]["id"] == name


def test_examples_cover_every_block_and_at_least_five_pages() -> None:
    assert Counter(spec["spec_version"] for spec in EXAMPLES.values()) == {1: 10, 2: 6}
    assert {spec["block"] for spec in EXAMPLES.values()} == set(component_spec.BLOCKS)
    assert len({spec["page"] for spec in EXAMPLES.values()}) >= 5


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("block", "iframe"),
        ("page", "admin"),
        ("slot", "sidebar"),
        ("spec_version", 3),
        ("id", "Not An Id"),
    ],
)
def test_unknown_top_level_values_fail(key: str, value: Any) -> None:
    spec = example()
    spec[key] = value

    assert key in rejected(spec)


def test_unknown_source_fails() -> None:
    spec = example()
    spec["source"]["name"] = "users"

    assert "source.name" in rejected(spec)


def test_unknown_field_fails() -> None:
    spec = example()
    spec["fields"].append({"field": "hourlyRate"})

    assert "fields" in rejected(spec)


def test_a_field_from_another_source_fails() -> None:
    spec = example("week-time-entries")
    spec["fields"].append({"field": "status"})

    assert "fields" in rejected(spec)


def test_a_slot_the_page_does_not_have_fails() -> None:
    spec = example()
    spec["slot"] = "details_panel"

    assert "slot" in rejected(spec)


def test_non_empty_actions_are_rejected_in_v1() -> None:
    spec = example()
    spec["actions"] = [{"type": "change_status"}]

    assert "actions" in rejected(spec)


def test_the_editing_examples_use_every_action() -> None:
    used = {a["type"] for spec in EXAMPLES.values() for a in spec["actions"]}

    assert used == set(component_spec.ACTIONS)


def test_a_v2_spec_needs_an_action() -> None:
    spec = example("edit-bug-status")
    spec["actions"] = []

    assert "actions" in rejected(spec)


@pytest.mark.parametrize(
    "action",
    [
        {"type": "delete"},
        {"type": "change_status", "endpoint": "/api/v3/users"},
        {},
    ],
)
def test_unknown_actions_fail(action: dict[str, str]) -> None:
    spec = example("edit-bug-status")
    spec["actions"] = [action]

    assert "actions.0" in rejected(spec)


def test_an_action_is_named_once() -> None:
    spec = example("edit-bug-status")
    spec["actions"] *= 2

    assert "actions" in rejected(spec)


@pytest.mark.parametrize("block", component_spec.BLOCKS)
@pytest.mark.parametrize("action", component_spec.ACTIONS)
def test_an_action_must_fit_its_block(action: str, block: str) -> None:
    field = component_spec.ACTIONS[action].field
    settings = {
        "chart": {"type": "bar", "group_by": "status", "measure": "count"},
        "card": {"mode": "list"},
        "board": {"column_field": field or "status"},
    }
    spec = example("edit-bug-status")
    spec.update(
        block=block,
        fields=[{"field": "subject"}, {"field": field or "status"}],
        actions=[{"type": action}],
    )
    spec["source"]["limit"] = 5
    if block in settings:
        spec[block] = settings[block]

    result = validate_component_spec(spec)

    assert result.passed is (block in component_spec.ACTIONS[action].controls)


def test_a_cell_can_only_be_edited_when_it_is_shown() -> None:
    spec = example("edit-bug-status")
    spec["fields"] = [{"field": "subject"}]

    assert "fields" in rejected(spec)


def test_a_card_moves_only_between_the_values_it_changes() -> None:
    spec = example("move-cards-by-status")
    spec["board"]["column_field"] = "priority"

    assert "board.column_field" in rejected(spec)


@pytest.mark.parametrize("mode", ["count", "sum"])
def test_a_form_needs_a_card_with_rows(mode: str) -> None:
    spec = example("log-my-time")
    spec["card"] = {"mode": mode, **({"field": "spentTime"} if mode == "sum" else {})}

    assert "card.mode" in rejected(spec)


def test_only_work_packages_can_be_edited() -> None:
    spec = example("open-versions")
    spec.update(spec_version=2, actions=[{"type": "change_status"}])

    assert validate_component_spec(spec).passed is False


@pytest.mark.parametrize("key", ["url", "html", "script"])
def test_extra_properties_are_rejected(key: str) -> None:
    spec = example()
    spec[key] = "https://example.com"

    assert "Additional properties" in rejected(spec)


def test_extra_source_properties_are_rejected() -> None:
    spec = example()
    spec["source"]["endpoint"] = "/api/v3/users"

    assert "Additional properties" in rejected(spec)


@pytest.mark.parametrize(
    "title", ["<b>Tasks</b>", "", "x" * 81, 'say "hi"', "tab\there"]
)
def test_titles_carry_plain_text_only(title: str) -> None:
    spec = example()
    spec["title"] = title

    assert "title" in rejected(spec)


def test_labels_carry_plain_text_only() -> None:
    spec = example()
    spec["fields"][0]["label"] = "<img src=x onerror=alert(1)>"

    assert "fields.0.label" in rejected(spec)


def test_filter_values_carry_plain_text_only() -> None:
    spec = example()
    spec["source"]["filters"][0]["values"] = ["<script>"]

    assert "source.filters.0.values.0" in rejected(spec)


def test_row_limit() -> None:
    spec = example()
    spec["source"]["limit"] = component_spec.MAX_ROWS + 1

    assert "source.limit" in rejected(spec)


def test_field_limit() -> None:
    spec = example("week-time-entries")
    spec["fields"] = [{"field": "id"}] * (component_spec.MAX_FIELDS + 1)

    assert "fields" in rejected(spec)


def test_a_list_shows_at_most_four_fields() -> None:
    spec = example()
    spec["fields"] = [
        {"field": name} for name in ("subject", "status", "type", "id", "project")
    ]

    assert "fields" in rejected(spec)


def test_a_card_list_shows_at_most_ten_rows() -> None:
    spec = example("milestones-due")
    spec["source"]["limit"] = component_spec.MAX_CARD_ROWS + 1

    assert "source.limit" in rejected(spec)


def test_a_chart_needs_its_chart_settings() -> None:
    spec = example("status-pie")
    del spec["chart"]

    assert "chart" in rejected(spec)


def test_a_table_takes_no_block_settings() -> None:
    spec = example("open-versions")
    spec["board"] = {"column_field": "status"}

    validate = validate_component_spec(spec)
    assert validate.passed is False


def test_a_chart_groups_only_by_groupable_fields() -> None:
    spec = example("status-pie")
    spec["chart"]["group_by"] = "subject"

    assert "chart.group_by" in rejected(spec)


def test_a_sum_needs_a_number_field() -> None:
    spec = example("hours-by-project")
    spec["chart"]["measure_field"] = "comment"
    assert "chart.measure_field" in rejected(spec)

    spec = example("hours-by-project")
    del spec["chart"]["measure_field"]
    assert "chart" in rejected(spec)


def test_a_count_takes_no_measure_field() -> None:
    spec = example("status-pie")
    spec["chart"]["measure_field"] = "estimatedTime"

    assert "chart" in rejected(spec)


def test_filters_must_belong_to_the_source() -> None:
    spec = example("week-time-entries")
    spec["source"]["filters"].append({"field": "status", "operator": "o", "values": []})

    assert "source.filters.2.field" in rejected(spec)


def test_custom_fields_only_on_work_packages() -> None:
    spec = example()
    spec["source"]["filters"].append(
        {"field": "customField7", "operator": "=", "values": ["1"]}
    )
    assert validate_component_spec(spec).passed is True

    spec = example("week-time-entries")
    spec["fields"].append({"field": "customField7"})
    assert "fields" in rejected(spec)


def test_the_current_user_cannot_be_sorted_or_charted() -> None:
    spec = {
        "spec_version": 1,
        "id": "me",
        "page": "my_page",
        "slot": "page_top",
        "title": "Me",
        "block": "card",
        "card": {"mode": "list"},
        "source": {"name": "current_user"},
        "fields": [{"field": "name"}],
        "actions": [],
    }
    assert validate_component_spec(spec).passed is True

    spec["source"]["sort"] = [{"field": "id", "direction": "asc"}]
    assert "source.sort" in rejected(spec)

    del spec["source"]["sort"]
    spec["block"] = "chart"
    del spec["card"]
    spec["chart"] = {"type": "bar", "group_by": "name", "measure": "count"}
    assert "block" in rejected(spec)


def add(spec: dict[str, Any]) -> dict[str, Any]:
    return {"action": "add_component", "target": spec["id"], "value": spec}


def test_add_component_passes_both_gates() -> None:
    schema_result, safety_result = run_governance_gates(add(example()))

    assert schema_result.passed is True, schema_result.reason
    assert safety_result.passed is True


def test_add_component_target_must_be_the_spec_id() -> None:
    diff = add(example())
    diff["target"] = "something-else"

    schema_result, _ = run_governance_gates(diff)

    assert schema_result.passed is False
    assert "spec id" in schema_result.reason


def test_add_component_checks_the_spec() -> None:
    spec = example()
    spec["actions"] = [{"type": "change_status"}]

    schema_result, _ = run_governance_gates(add(spec))

    assert schema_result.passed is False
    assert "value.actions" in schema_result.reason


def test_add_component_needs_a_spec() -> None:
    schema_result, _ = run_governance_gates(
        {"action": "add_component", "target": "my-open-tasks"}
    )

    assert schema_result.passed is False


@pytest.mark.parametrize("page", component_spec.PAGES)
def test_remove_component_takes_an_id_and_a_page(page: str) -> None:
    assert run_governance_gates(
        {"action": "remove_component", "target": "my-open-tasks", "value": page}
    )[1].passed


@pytest.mark.parametrize(
    "diff",
    [
        {"target": "my-open-tasks"},
        {"target": "my-open-tasks", "value": "x"},
        {"target": "#main-menu", "value": "my_page"},
    ],
    ids=["no-page", "unknown-page", "not-an-id"],
)
def test_remove_component_refuses_anything_else(diff: dict[str, Any]) -> None:
    schema_result, _ = run_governance_gates({"action": "remove_component", **diff})

    assert schema_result.passed is False


def test_components_in_a_composite_are_checked() -> None:
    first = example()
    second = example("overdue-card")
    composite = {
        "action": "composite",
        "target": "view",
        "value": [add(first), add(second)],
    }
    assert run_governance_gates(composite)[0].passed is True

    composite["value"][1]["target"] = "wrong"
    assert run_governance_gates(composite)[0].passed is False


def test_the_widget_places_and_removes_components() -> None:
    assert change_applies(add(example())) is True
    assert (
        change_applies(
            {
                "action": "remove_component",
                "target": "my-open-tasks",
                "value": "my_page",
            }
        )
        is True
    )
