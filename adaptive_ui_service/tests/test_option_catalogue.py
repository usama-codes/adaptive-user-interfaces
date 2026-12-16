# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import asyncio
import json
import re
from pathlib import Path

import pytest

from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.services import option_catalogue
from adaptive_ui_service.app.services.option_catalogue import (
    CatalogueService,
    OptionCatalogue,
    OptionError,
)

DATA = Path(__file__).parent / "data"
QUERY_FORM = json.loads((DATA / "query_form.json").read_text(encoding="utf-8"))
SCHEMA = json.loads(
    (Path(__file__).parents[1] / "schemas" / "diff.json").read_text(encoding="utf-8")
)
WIDGET_JS = Path(__file__).parents[2] / "widget" / "adaptive-intent-widget.js"

STATUSES = {
    "_embedded": {
        "elements": [
            {"id": 1, "name": "New"},
            {"id": 7, "name": "In progress"},
            {"id": 12, "name": "Closed"},
            {"id": 13, "name": "On hold"},
        ]
    }
}
PEOPLE = {
    "_embedded": {
        "elements": [
            {"id": 4, "name": "Ayesha Khan"},
            {"id": 5, "name": "Ali Raza"},
            {"id": 6, "name": "Ali Ahmed"},
        ]
    }
}
TYPES = {
    "_embedded": {
        "elements": [
            {"id": 1, "name": "Task"},
            {"id": 6, "name": "User story"},
            {"id": 7, "name": "Bug"},
        ]
    }
}


class FakeClient:
    def __init__(self, fail: set[str] | None = None, form_fails: bool = False) -> None:
        self.fail = fail or set()
        self.form_fails = form_fails
        self.calls: list[str] = []

    async def post(self, path: str, body: dict) -> dict:
        self.calls.append(f"POST {path}")
        if self.form_fails:
            raise RuntimeError("OpenProject is down")
        return QUERY_FORM

    async def get(self, path: str, params: dict | None = None) -> dict:
        self.calls.append(f"GET {path}")
        kind = path.split("?")[0].rsplit("/", 1)[-1]
        if kind in self.fail:
            raise RuntimeError(f"{kind} failed")
        return {"statuses": STATUSES, "principals": PEOPLE, "types": TYPES}.get(
            kind, {"_embedded": {"elements": []}}
        )


@pytest.fixture
def live() -> OptionCatalogue:
    return asyncio.run(option_catalogue.fetch_catalogue(FakeClient(), 7))


def _query(value: dict) -> dict:
    return {"action": "set_query", "target": "work_packages", "value": value}


def _only(field: str, operator: str, *values: str) -> dict:
    return {"filters": [{"field": field, "operator": operator, "values": list(values)}]}


# -- reading OpenProject ---------------------------------------------------


def test_the_query_form_lists_filters_operators_and_value_types(live) -> None:
    status = live.filters["status"]
    assert status.name == "Status"
    assert status.operators == ("o", "=", "c", "!", "*")
    assert status.value_types == {"=": "[]Status", "!": "[]Status"}
    assert live.filters["dueDate"].value_types["<>d"] == "[2]Date"
    assert live.filters["customField14"].values is not None
    assert live.groups["targetVersions"] == "Target versions"
    assert "subject-asc" in live.sorts


def test_value_lists_are_read_from_the_links_the_form_gives(live) -> None:
    assert [value.name for value in live.filters["status"].values] == [
        "New",
        "In progress",
        "Closed",
        "On hold",
    ]
    assert live.filters["assigneeOrGroup"].values[0].name == "Ayesha Khan"


def test_a_value_list_that_fails_to_load_is_left_unknown() -> None:
    catalogue = asyncio.run(
        option_catalogue.fetch_catalogue(FakeClient(fail={"statuses"}), 7)
    )

    assert catalogue.filters["status"].values is None
    with pytest.raises(OptionError, match="couldn't look up"):
        catalogue.resolve_query(_only("status", "=", "In progress"))
    assert catalogue.resolve_query(_only("status", "=", "7"))["filters"][0][
        "values"
    ] == ["7"]


# -- resolution ------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("In progress", "7"),
        ("in_progress", "7"),
        ("IN PROGRESS", "7"),
        ("7", "7"),
        ("on-hold", "13"),
    ],
)
def test_status_names_become_this_instances_ids(live, written, expected) -> None:
    resolved = live.resolve_query(_only("status", "=", written))

    assert resolved == {
        "filters": [{"field": "status", "operator": "=", "values": [expected]}]
    }


def test_plural_and_spaced_names_match(live) -> None:
    live = OptionCatalogue.from_json(
        {
            **live.to_json(),
            "filters": {
                **live.to_json()["filters"],
                "type": {
                    **live.to_json()["filters"]["type"],
                    "values": [
                        {"id": "7", "name": "Bug"},
                        {"id": "6", "name": "User story"},
                    ],
                },
            },
        }
    )
    assert live.resolve_query(_only("type", "=", "bugs"))["filters"][0]["values"] == [
        "7"
    ]
    assert live.resolve_query(_only("type", "=", "user stories"))["filters"][0][
        "values"
    ] == ["6"]


def test_people_are_matched_by_name_and_me(live) -> None:
    resolved = live.resolve_query(
        {
            "filters": [
                {
                    "field": "assigneeOrGroup",
                    "operator": "=",
                    "values": ["Ayesha", "me"],
                }
            ]
        }
    )
    assert resolved["filters"][0]["values"] == ["4", "me"]


def test_an_ambiguous_name_asks_which_one(live) -> None:
    with pytest.raises(OptionError, match="Ali Raza, Ali Ahmed"):
        live.resolve_query(_only("assigneeOrGroup", "=", "Ali"))


def test_an_unknown_status_lists_the_real_ones(live) -> None:
    with pytest.raises(OptionError) as error:
        live.resolve_query(_only("status", "=", "Doing"))

    assert str(error.value) == (
        'There is no status called "Doing" here. Pick one of: New, In progress, '
        "Closed, On hold."
    )


def test_an_unknown_person_is_not_listed(live) -> None:
    with pytest.raises(OptionError) as error:
        live.resolve_query(_only("assigneeOrGroup", "=", "Zara"))

    assert "Ayesha" not in str(error.value)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (_only("password", "=", "admin"), "can't be filtered by"),
        (_only("manualSort", "ow"), "can't be filtered by"),
        (_only("dueDate", "o"), 'can\'t use "o"'),
        (_only("status", "o", "7"), "takes no value"),
        (_only("status", "="), "needs a value"),
        (_only("dueDate", "<t-", "soon"), "not a whole number"),
        (_only("dueDate", "=d", "next week"), "not a date"),
        (_only("assigneeOrGroup", "=", "1 OR 1=1"), "no assignee or belonging group"),
        (_only("isMilestone", "=", "maybe"), "true or false"),
        ({"sort_by": {"field": "password", "direction": "asc"}}, "can't be sorted"),
        ({"group_by": "everything"}, "can't be grouped"),
        ({"remove_filters": ["password"]}, "can't be filtered by"),
        (
            {
                "filters": [
                    {"field": "status", "operator": "o", "values": []},
                    {"field": "status", "operator": "c", "values": []},
                ]
            },
            "only once",
        ),
    ],
)
def test_options_the_table_lacks_are_refused(live, value, message) -> None:
    with pytest.raises(OptionError, match=re.escape(message)):
        live.resolve_query(value)


def test_free_values_are_checked_and_normalized(live) -> None:
    resolved = live.resolve_query(
        {
            "filters": [
                {"field": "subject", "operator": "~", "values": [" login page "]},
                {"field": "isMilestone", "operator": "=", "values": ["yes"]},
                {"field": "dueDate", "operator": "<>d", "values": ["2027-01-01"]},
            ]
        }
    )

    assert [item["values"] for item in resolved["filters"]] == [
        ["login page"],
        ["t"],
        ["2027-01-01", ""],
    ]


def test_fields_sorts_and_groups_resolve_by_alias_or_label(live) -> None:
    resolved = live.resolve_query(
        {
            "filters": [{"field": "Finish date", "operator": "w", "values": []}],
            "sort_by": {"field": "Subject", "direction": "desc"},
            "group_by": "version",
        }
    )

    assert resolved == {
        "filters": [{"field": "dueDate", "operator": "w", "values": []}],
        "sort_by": {"field": "subject", "direction": "desc"},
        "group_by": "targetVersions",
    }


def test_resolve_change_walks_composites_and_columns(live) -> None:
    change = {
        "action": "composite",
        "target": "view",
        "value": [
            _query(_only("status", "=", "In progress")),
            {"action": "select_view", "target": "work_packages", "value": "gantt"},
            {"action": "set_column_visibility", "target": "version", "value": True},
            {"action": "set_column_visibility", "target": "assignedTo", "value": False},
        ],
    }

    resolved = live.resolve_change(change)

    assert resolved["value"][0]["value"]["filters"][0]["values"] == ["7"]
    assert resolved["value"][1] == change["value"][1]
    assert resolved["value"][2]["target"] == "targetVersions"
    # The widget maps assignedTo itself.
    assert resolved["value"][3]["target"] == "assignedTo"


def test_resolution_is_idempotent(live) -> None:
    once = live.resolve_query(
        {
            "filters": [
                {"field": "status", "operator": "=", "values": ["In progress"]}
            ],
            "group_by": "version",
        }
    )
    assert live.resolve_query(once) == once


def test_the_prompt_summary_names_no_person(live) -> None:
    summary = json.dumps(live.prompt_summary())

    assert "In progress" in summary
    assert "Ayesha" not in summary
    assert "manualSort" not in summary


# -- snapshot, drift and cache ---------------------------------------------


def test_the_snapshot_round_trips_and_keeps_no_person(live) -> None:
    snapshot = option_catalogue.for_snapshot(live)

    assert OptionCatalogue.from_json(snapshot.to_json()) == snapshot
    assert snapshot.filters["assigneeOrGroup"].values is None
    assert snapshot.filters["status"].values == live.filters["status"].values


def test_merge_keeps_values_only_when_every_project_agrees(live) -> None:
    other = OptionCatalogue.from_json(
        {
            **live.to_json(),
            "filters": {
                **live.to_json()["filters"],
                "assigneeOrGroup": {
                    **live.to_json()["filters"]["assigneeOrGroup"],
                    "values": [{"id": "9", "name": "Someone else"}],
                },
            },
        }
    )
    merged = option_catalogue.merge([live, other])

    assert merged.filters["status"].values == live.filters["status"].values
    assert merged.filters["assigneeOrGroup"].values is None


def test_drift_lists_new_filters_values_and_groupings(live) -> None:
    newer = OptionCatalogue.from_json(
        {
            **live.to_json(),
            "filters": {
                **live.to_json()["filters"],
                "status": {
                    **live.to_json()["filters"]["status"],
                    "values": [
                        *live.to_json()["filters"]["status"]["values"],
                        {"id": "20", "name": "Blocked"},
                    ],
                },
                "risk": {"name": "Risk", "operators": ["="], "value_types": {}},
            },
            "groups": {**live.groups, "risk": "Risk"},
        }
    )

    assert option_catalogue.drift(live, newer) == [
        "status Blocked (id 20)",
        "filter risk (Risk)",
        "grouping risk (Risk)",
    ]
    assert option_catalogue.drift(newer, live) == []


def test_the_service_reads_each_project_once_until_it_expires(live) -> None:
    client = FakeClient()
    service = CatalogueService(snapshot=live, ttl=600)

    async def run() -> tuple[OptionCatalogue, OptionCatalogue]:
        first, second = await asyncio.gather(
            service.get(client, 7), service.get(client, 7)
        )
        return first, second

    first, second = asyncio.run(run())

    assert first is second
    assert first.source == "live"
    assert client.calls.count("POST /api/v3/queries/form") == 1


def test_the_service_falls_back_to_the_snapshot(live) -> None:
    snapshot = option_catalogue.for_snapshot(live)
    service = CatalogueService(snapshot=snapshot, retry_after=60)

    catalogue = asyncio.run(service.get(FakeClient(form_fails=True), 7))

    assert catalogue is snapshot
    assert service.cached(7) is snapshot


# -- coverage: what OpenProject offers, everything else can express ----------


SNAPSHOT = option_catalogue.load_snapshot()


def test_the_schema_widget_and_service_accept_every_operator_openproject_has() -> None:
    offered = {op for f in SNAPSHOT.filters.values() for op in f.operators}
    widget_block = re.search(
        r"const QUERY_OPERATORS = new Set\(\[(.*?)\]\);", WIDGET_JS.read_text(), re.S
    )
    widget = set(re.findall(r'"([^"]+)"', widget_block.group(1)))
    schema = set(SCHEMA["$defs"]["filter"]["properties"]["operator"]["enum"])

    assert offered <= set(option_catalogue.QUERY_OPERATORS)
    assert set(option_catalogue.QUERY_OPERATORS) == widget == schema


def test_the_schema_and_widget_use_the_service_value_pattern() -> None:
    widget = re.search(r"const QUERY_VALUE = /(.*?)/;", WIDGET_JS.read_text())
    schema = SCHEMA["$defs"]["filter"]["properties"]["values"]["items"]["pattern"]

    assert schema == option_catalogue.QUERY_VALUE_PATTERN
    assert widget.group(1) == option_catalogue.QUERY_VALUE_PATTERN


IDENTIFIER = re.compile(SCHEMA["$defs"]["filter"]["properties"]["field"]["pattern"])


def test_every_filter_sort_grouping_and_column_fits_the_schema() -> None:
    names = [
        *SNAPSHOT.filters,
        *(key.rsplit("-", 1)[0] for key in SNAPSHOT.sorts),
        *SNAPSHOT.groups,
        *SNAPSHOT.columns,
    ]
    assert [name for name in names if not IDENTIFIER.fullmatch(name)] == []


def test_every_manifest_query_and_column_change_exists_in_openproject() -> None:
    refused = {}
    for capability in load_manifest():
        try:
            SNAPSHOT.resolve_change(capability.ui_change)
        except OptionError as error:
            refused[capability.capability_id] = str(error)

    assert refused == {}


def test_every_status_type_priority_and_grouping_has_a_fast_path_entry() -> None:
    manifest = load_manifest()
    applied = [
        SNAPSHOT.resolve_change(c.ui_change)["value"]
        for c in manifest
        if c.ui_change.get("action") == "set_query"
    ]
    filtered = {
        (item["field"], tuple(item["values"]))
        for value in applied
        for item in value.get("filters", [])
        if item["operator"] == "="
    }
    grouped = {value["group_by"] for value in applied if value.get("group_by")}

    for field in ("status", "type", "priority"):
        for option in SNAPSHOT.filters[field].values:
            assert (field, (option.id,)) in filtered, f"{field} {option.name}"
    assert {g for g in SNAPSHOT.groups if not g.startswith("customField")} <= grouped


def test_an_expired_catalogue_is_served_while_a_new_one_is_read(live) -> None:
    client = FakeClient()
    service = CatalogueService(snapshot=live, ttl=0)

    async def run() -> tuple[OptionCatalogue, OptionCatalogue, int]:
        first = await service.get(client, 7)
        second = await service.get(client, 7)
        await asyncio.sleep(0)
        return first, second, client.calls.count("POST /api/v3/queries/form")

    first, second, reads_started = asyncio.run(run())

    assert second is first
    assert reads_started == 2
