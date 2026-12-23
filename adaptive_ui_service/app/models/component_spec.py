# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Component spec v1 (T6.1): the contract for generated components.

A spec describes one read-only component: the page and slot it goes in, the
data source it reads through ``/api/v3`` in the user's own session, and the
building block that lays the data out. The LLM writes specs; the widget's
renderer draws them. No spec carries HTML, code or a URL.

This module is the source of truth. ``schemas/component_spec.json`` is generated
from it; regenerate with
``.venv/bin/python -m adaptive_ui_service.app.models.component_spec``.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SPEC_VERSION = 1
SCHEMA_PATH = Path(__file__).parents[2] / "schemas" / "component_spec.json"
SCHEMA_ID = "component_spec.json"

MAX_FIELDS = 8
MAX_LIST_FIELDS = 4
MAX_ROWS = 50
MAX_CARD_ROWS = 10
MAX_FILTERS = 5
MAX_SORTS = 3

# Provisional until T6.8 surveys the pages: every page has a slot above and
# below its main content, and the single work package also has its details panel.
PAGE_SLOTS: dict[str, tuple[str, ...]] = {
    "work_packages": ("page_top", "page_bottom"),
    "work_package": ("page_top", "page_bottom", "details_panel"),
    "boards": ("page_top", "page_bottom"),
    "gantt": ("page_top", "page_bottom"),
    "calendar": ("page_top", "page_bottom"),
    "project_overview": ("page_top", "page_bottom"),
    "my_page": ("page_top", "page_bottom"),
    "time_tracking": ("page_top", "page_bottom"),
    "meetings": ("page_top", "page_bottom"),
}
PAGES = tuple(PAGE_SLOTS)
# How a reply to the user names each page.
PAGE_NAMES = {
    "work_packages": "the work packages page",
    "work_package": "the work package page",
    "boards": "the boards page",
    "gantt": "the Gantt page",
    "calendar": "the calendar page",
    "project_overview": "the project overview",
    "my_page": "My Page",
    "time_tracking": "the time tracking page",
    "meetings": "the meetings page",
}
# These belong to the user, not to a project, so neither do their components.
PERSONAL_PAGES = frozenset({"my_page", "time_tracking"})
SLOTS = tuple(dict.fromkeys(slot for slots in PAGE_SLOTS.values() for slot in slots))

BLOCKS = ("table", "list", "card", "chart", "board")
CHART_TYPES = ("bar", "line", "pie")
CARD_MODES = ("count", "sum", "list")
SCOPES = ("current_project", "all_projects")

# Field kinds decide what a field can do: group a chart or board (reference,
# enum, date) or be summed (number, duration).
GROUPABLE_KINDS = frozenset({"reference", "enum", "date"})
SUMMABLE_KINDS = frozenset({"number", "duration"})

# The operators and value rule of the work-package filter in diff.json, and the two
# that only the meetings ``time`` filter takes.
OPERATORS = (
    "o",
    "c",
    "*",
    "!*",
    "=",
    "!",
    "&=",
    "~",
    "!~",
    "**",
    "ow",
    "l",
    "<t-",
    ">t-",
    "t-",
    "<t+",
    ">t+",
    "t+",
    "t",
    "w",
    "=d",
    "<>d",
    ">d",
    "<d",
    ">=d",
    ">=",
    "<=",
    "<",
    ">",
    "upcoming",
    "past",
)
FILTER_VALUE_PATTERN = '^[^\\u0000-\\u001f<>"`\\\\]{0,100}$'
TEXT_PATTERN = '^[^\\u0000-\\u001f<>"`\\\\]*$'
ID_PATTERN = "^[a-z][a-z0-9_-]{0,47}$"
CUSTOM_FIELD_PATTERN = "^customField[1-9][0-9]{0,5}$"


@dataclass(frozen=True)
class Source:
    """A data source a spec may read. Names are /api/v3 attribute names.

    ``services/data_sources.py`` (T6.4) maps each to its endpoint and permissions.
    """

    fields: dict[str, str]
    filters: tuple[str, ...]
    sorts: tuple[str, ...]
    blocks: tuple[str, ...] = BLOCKS
    custom_fields: bool = False

    @property
    def groupable(self) -> tuple[str, ...]:
        return tuple(n for n, k in self.fields.items() if k in GROUPABLE_KINDS)

    @property
    def summable(self) -> tuple[str, ...]:
        return tuple(n for n, k in self.fields.items() if k in SUMMABLE_KINDS)


SOURCES: dict[str, Source] = {
    "work_packages": Source(
        fields={
            "id": "number",
            "subject": "text",
            "type": "reference",
            "status": "reference",
            "priority": "reference",
            "assignee": "reference",
            "responsible": "reference",
            "author": "reference",
            "project": "reference",
            "version": "reference",
            "category": "reference",
            "startDate": "date",
            "dueDate": "date",
            "percentageDone": "number",
            "estimatedTime": "duration",
            "remainingTime": "duration",
            "spentTime": "duration",
            # Formatted by OpenProject ("10.00 €"), so they cannot be summed.
            "laborCosts": "text",
            "materialCosts": "text",
            "overallCosts": "text",
            "createdAt": "datetime",
            "updatedAt": "datetime",
        },
        # The standard filters of the query form; names this instance lacks are
        # refused later by the option gate, as for set_query.
        filters=(
            "assignee",
            "assigneeOrGroup",
            "author",
            "blocked",
            "category",
            "createdAt",
            "datesInterval",
            "dueDate",
            "duration",
            "estimatedTime",
            "id",
            "isMilestone",
            "parent",
            "percentageDone",
            "priority",
            "project",
            "responsible",
            "search",
            "startDate",
            "status",
            "subject",
            "subprojectId",
            "targetVersion",
            "type",
            "updatedAt",
            "watcher",
        ),
        sorts=(
            "id",
            "subject",
            "type",
            "status",
            "priority",
            "assignee",
            "responsible",
            "author",
            "project",
            "targetVersions",
            "category",
            "startDate",
            "dueDate",
            "percentageDone",
            "estimatedTime",
            "remainingTime",
            "createdAt",
            "updatedAt",
        ),
        custom_fields=True,
    ),
    "time_entries": Source(
        fields={
            "id": "number",
            "spentOn": "date",
            "hours": "duration",
            "user": "reference",
            "workPackage": "reference",
            "activity": "reference",
            "project": "reference",
            "comment": "text",
            "createdAt": "datetime",
            "updatedAt": "datetime",
        },
        filters=(
            "activity",
            "createdAt",
            "ongoing",
            "project",
            "spentOn",
            "updatedAt",
            "user",
        ),
        sorts=("id", "hours", "spentOn", "createdAt", "updatedAt"),
    ),
    "meetings": Source(
        fields={
            "id": "number",
            "title": "text",
            "location": "text",
            "startTime": "datetime",
            "endTime": "datetime",
            "duration": "number",
            "state": "enum",
            "author": "reference",
            "project": "reference",
            "createdAt": "datetime",
            "updatedAt": "datetime",
        },
        filters=(
            "attendedUser",
            "author",
            "datesInterval",
            "invitedUser",
            "project",
            "state",
            "time",
            "title",
            "type",
        ),
        sorts=("id", "startTime"),
    ),
    "versions": Source(
        fields={
            "id": "number",
            "name": "text",
            "description": "text",
            "startDate": "date",
            "endDate": "date",
            "status": "enum",
            "sharing": "enum",
            "definingProject": "reference",
            "createdAt": "datetime",
            "updatedAt": "datetime",
        },
        filters=("name", "sharing", "status"),
        sorts=("id", "name"),
    ),
    "project_members": Source(
        fields={
            "id": "number",
            "principal": "reference",
            "roles": "reference",
            "project": "reference",
            "createdAt": "datetime",
            "updatedAt": "datetime",
        },
        filters=(
            "createdAt",
            "group",
            "name",
            "principal",
            "project",
            "role",
            "status",
            "updatedAt",
        ),
        sorts=("id", "name", "status", "createdAt", "updatedAt"),
    ),
    "news": Source(
        fields={
            "id": "number",
            "title": "text",
            "summary": "text",
            "author": "reference",
            "project": "reference",
            "createdAt": "datetime",
            "updatedAt": "datetime",
        },
        filters=("project",),
        sorts=("id", "createdAt", "updatedAt"),
    ),
    "current_user": Source(
        fields={
            "id": "number",
            "name": "text",
            "login": "text",
            "firstName": "text",
            "lastName": "text",
        },
        filters=(),
        sorts=(),
        blocks=("card", "list"),
    ),
}


def _text(max_length: int) -> dict[str, Any]:
    return {
        "type": "string",
        "minLength": 1,
        "maxLength": max_length,
        "pattern": TEXT_PATTERN,
    }


def _names(names: tuple[str, ...], custom_fields: bool) -> dict[str, Any]:
    if not custom_fields:
        return {"enum": list(names)}
    return {"anyOf": [{"enum": list(names)}, {"pattern": CUSTOM_FIELD_PATTERN}]}


def _source_rule(name: str, source: Source) -> dict[str, Any]:
    def names(values: tuple[str, ...]) -> dict[str, Any]:
        return _names(values, source.custom_fields)

    def item_fields(values: tuple[str, ...]) -> dict[str, Any]:
        if not values:
            return {"maxItems": 0}
        return {"items": {"properties": {"field": names(values)}}}

    return {
        "if": {
            "properties": {"source": {"properties": {"name": {"const": name}}}},
            "required": ["source"],
        },
        "then": {
            "properties": {
                "block": {"enum": list(source.blocks)},
                "fields": item_fields(tuple(source.fields)),
                "source": {
                    "properties": {
                        "filters": item_fields(source.filters),
                        "sort": item_fields(source.sorts),
                    }
                },
                "chart": {
                    "properties": {
                        "group_by": names(source.groupable),
                        "measure_field": {"enum": list(source.summable)},
                    }
                },
                "board": {"properties": {"column_field": names(source.groupable)}},
                "card": {"properties": {"field": {"enum": list(source.summable)}}},
            }
        },
    }


def _page_rule(page: str, slots: tuple[str, ...]) -> dict[str, Any]:
    return {
        "if": {"properties": {"page": {"const": page}}, "required": ["page"]},
        "then": {"properties": {"slot": {"enum": list(slots)}}},
    }


def _block_rule(block: str, then: dict[str, Any]) -> dict[str, Any]:
    return {
        "if": {"properties": {"block": {"const": block}}, "required": ["block"]},
        "then": then,
    }


def _block_rules() -> list[dict[str, Any]]:
    no_config = {
        "not": {"anyOf": [{"required": [k]} for k in ("chart", "card", "board")]}
    }

    def only(key: str) -> dict[str, Any]:
        others = [k for k in ("chart", "card", "board") if k != key]
        return {
            "required": [key],
            "not": {"anyOf": [{"required": [k]} for k in others]},
        }

    return [
        _block_rule("table", no_config),
        _block_rule(
            "list",
            {**no_config, "properties": {"fields": {"maxItems": MAX_LIST_FIELDS}}},
        ),
        _block_rule("chart", only("chart")),
        _block_rule("board", only("board")),
        _block_rule("card", only("card")),
        {
            "if": {
                "properties": {
                    "block": {"const": "card"},
                    "card": {"properties": {"mode": {"const": "list"}}},
                },
                "required": ["block", "card"],
            },
            "then": {
                "properties": {
                    "source": {"properties": {"limit": {"maximum": MAX_CARD_ROWS}}}
                }
            },
        },
    ]


def build_schema() -> dict[str, Any]:
    """The JSON schema for component spec v1."""
    filter_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["field", "operator", "values"],
        "properties": {
            "field": {"type": "string"},
            "operator": {"enum": list(OPERATORS)},
            "values": {
                "type": "array",
                "maxItems": 20,
                "items": {"type": "string", "pattern": FILTER_VALUE_PATTERN},
            },
        },
    }
    sort_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["field", "direction"],
        "properties": {
            "field": {"type": "string"},
            "direction": {"enum": ["asc", "desc"]},
        },
    }
    field_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["field"],
        "properties": {"field": {"type": "string"}, "label": _text(40)},
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SCHEMA_ID,
        "title": "Adaptive UI Component Spec",
        "description": (
            "One generated, read-only component (v1). Generated from "
            "adaptive_ui_service/app/models/component_spec.py; do not edit by hand."
        ),
        "type": "object",
        "additionalProperties": False,
        "required": [
            "spec_version",
            "id",
            "page",
            "slot",
            "title",
            "block",
            "source",
            "fields",
            "actions",
        ],
        "properties": {
            "spec_version": {"const": SPEC_VERSION},
            "id": {"type": "string", "pattern": ID_PATTERN},
            "page": {"enum": list(PAGES)},
            "slot": {"enum": list(SLOTS)},
            "title": _text(80),
            "block": {"enum": list(BLOCKS)},
            "source": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name"],
                "properties": {
                    "name": {"enum": list(SOURCES)},
                    "scope": {"enum": list(SCOPES)},
                    "filters": {
                        "type": "array",
                        "maxItems": MAX_FILTERS,
                        "items": filter_schema,
                    },
                    "sort": {
                        "type": "array",
                        "maxItems": MAX_SORTS,
                        "items": sort_schema,
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_ROWS},
                },
            },
            "fields": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_FIELDS,
                "items": field_schema,
            },
            "chart": {
                "type": "object",
                "additionalProperties": False,
                "required": ["type", "group_by", "measure"],
                "properties": {
                    "type": {"enum": list(CHART_TYPES)},
                    "group_by": {"type": "string"},
                    "measure": {"enum": ["count", "sum"]},
                    "measure_field": {"type": "string"},
                },
                "if": {"properties": {"measure": {"const": "sum"}}},
                "then": {"required": ["measure_field"]},
                "else": {"not": {"required": ["measure_field"]}},
            },
            "card": {
                "type": "object",
                "additionalProperties": False,
                "required": ["mode"],
                "properties": {
                    "mode": {"enum": list(CARD_MODES)},
                    "field": {"type": "string"},
                },
                "if": {"properties": {"mode": {"const": "sum"}}},
                "then": {"required": ["field"]},
                "else": {"not": {"required": ["field"]}},
            },
            "board": {
                "type": "object",
                "additionalProperties": False,
                "required": ["column_field"],
                "properties": {"column_field": {"type": "string"}},
            },
            "actions": {"type": "array", "maxItems": 0},
        },
        "allOf": [
            *(_page_rule(page, slots) for page, slots in PAGE_SLOTS.items()),
            *(_source_rule(name, source) for name, source in SOURCES.items()),
            *_block_rules(),
        ],
    }


def schema_text() -> str:
    return json.dumps(build_schema(), indent=2) + "\n"


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(0 if SCHEMA_PATH.read_text(encoding="utf-8") == schema_text() else 1)
    SCHEMA_PATH.write_text(schema_text(), encoding="utf-8")
