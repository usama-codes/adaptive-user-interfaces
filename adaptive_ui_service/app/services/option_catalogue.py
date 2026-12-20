# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Every option the work-package table offers, as OpenProject itself lists it.

OpenProject describes its query options through the API: one
`POST /api/v3/queries/form` lists every filter with its operators and where its
values come from, every column, sort and grouping. Each value list (statuses,
types, people, versions, ...) is one more `GET`. This module reads that
description, caches it per project, and uses it to

- check that a change names a filter, operator, value, column, sort or grouping
  the table really has (the option gate),
- turn names into ids, so "In progress" becomes status 7 on this instance,
- tell the slow-path model what it can ask for.

The calendar and boards read the same work-package filters, so they share the
catalogue (T7.3). My Page is described by its grid form, which lists the
widgets a user may add; those are kept here too, although the assistant cannot
change My Page yet (changes are stored per project, and My Page has none).

When OpenProject cannot be reached, the snapshot committed in
`data/option_catalogue.json` is used instead. `scripts/option_catalogue.py`
writes that snapshot and reports what a live instance has that it does not.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import unquote

from loguru import logger

SNAPSHOT_PATH = Path(__file__).parents[2] / "data" / "option_catalogue.json"
SNAPSHOT_VERSION = 1

QUERY_ACTION = "set_query"
QUERY_TARGETS = ("work_packages", "calendar", "board")
# Pages that take filters only: no sort, grouping or columns.
FILTER_ONLY_TARGETS = frozenset({"calendar", "board"})
PAGE_NAMES = {
    "work_packages": "work-package table",
    "calendar": "calendar",
    "board": "board",
}
CALENDAR_VIEW_ACTION = "set_calendar_view"
# The views the calendar's toolbar offers (headerToolbar in wp-calendar.component.ts)
# and the cview URL value of each; OpenProject does not list them in its API.
CALENDAR_VIEWS = {"month": "dayGridMonth", "week": "dayGridWeek"}
MY_PAGE_SCOPE = "/my/page"
# Titles of My Page widgets (js.grid.widgets.*.title); others get their id.
MY_PAGE_WIDGET_NAMES = {
    "custom_text": "Custom text",
    "documents": "Documents",
    "news": "News",
    "project_favorites": "Favorite projects",
    "time_entries_current_user": "My spent time",
    "work_packages_accountable": "Work packages I am accountable for",
    "work_packages_assigned": "Work packages assigned to me",
    "work_packages_calendar": "Calendar",
    "work_packages_created": "Work packages created by me",
    "work_packages_table": "Work packages table",
    "work_packages_watched": "Work packages watched by me",
}
# Every operator OpenProject's work-package filters use. Mirrored in
# schemas/diff.json and in QUERY_OPERATORS in the widget.
QUERY_OPERATORS = (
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
)
# A filter value: plain text without markup characters (QUERY_VALUE in the widget).
QUERY_VALUE_PATTERN = r'^[^\u0000-\u001f<>"`\\]{0,100}$'

COLUMN_ACTION = "set_column_visibility"
COMPOSITE_ACTION = "composite"

# Capabilities scripts/generate_query_capabilities.py writes from the snapshot.
GENERATED_PREFIXES = (
    "query_status_",
    "query_type_",
    "query_priority_",
    "query_group_by_",
    "calendar_",
    "board_",
)
# Filters the table uses internally; nobody asks for them by name.
INTERNAL_FILTERS = frozenset({"manualSort", "typeahead"})
# Value lists that are not sent to the language model: people's names stay in
# the service. They are still used to turn a name the user typed into an id.
PRIVATE_VALUE_TYPES = frozenset({"User"})
# Value lists the slow-path prompt spells out, when they are this short.
PROMPT_MAX_VALUES = 30
MAX_VALUES_PER_LIST = 1000
MAX_VALUE_LENGTH = 100
ME = "me"
ME_WORDS = frozenset({"me", "myself", "i", "mine", "my"})
BOOLEAN_WORDS = {
    "t": "t",
    "true": "t",
    "yes": "t",
    "1": "t",
    "f": "f",
    "false": "f",
    "no": "f",
    "0": "f",
}

# Ids the manifest or a model may use that OpenProject spells differently.
# Each alias lists the ids to try, in order; the first one the instance has wins.
ALIASES: dict[str, tuple[str, ...]] = {
    "assignedTo": ("assignee",),
    "assigned_to": ("assignee",),
    "status_id": ("status",),
    "version": ("targetVersions", "targetVersion", "version"),
    "versions": ("targetVersions", "targetVersion", "version"),
    "fixedVersion": ("targetVersions", "targetVersion", "version"),
    "targetVersion": ("targetVersion", "targetVersions", "version"),
    "targetVersions": ("targetVersions", "targetVersion", "version"),
    "due": ("dueDate",),
    "finishDate": ("dueDate",),
}

# Column targets the manifest and the widget use for an OpenProject id
# (COLUMN_IDS in the widget); they are kept as they are.
WIDGET_COLUMN_ALIASES = {"assignedTo": "assignee"}

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}(T[\d:.]+(Z|[+-]\d{2}:?\d{2})?)?$")
_INTEGER = re.compile(r"^-?\d{1,12}$")
_FLOAT = re.compile(r"^-?\d{1,12}([.,]\d{1,6})?$")
_ID = re.compile(r"^[1-9]\d{0,11}$")
_TYPE = re.compile(r"^\[(\d*)\](\w+)$")


class OptionError(ValueError):
    """A change names something the table does not have. The message is
    written for the user and is also sent back to the slow-path model."""


@dataclass(frozen=True)
class Option:
    id: str
    name: str


@dataclass(frozen=True)
class FilterOption:
    id: str
    name: str
    operators: tuple[str, ...]
    # The value type for each operator that takes values, e.g. "[]Status",
    # "[1]Integer" or "[2]Date". Operators missing here take no value.
    value_types: Mapping[str, str]
    # The allowed values, when OpenProject lists them; None when the value is
    # free (text, numbers, dates) or the list could not be read.
    values: tuple[Option, ...] | None = None


@dataclass(frozen=True)
class OptionCatalogue:
    filters: Mapping[str, FilterOption]
    columns: Mapping[str, str]
    sorts: Mapping[str, str]
    groups: Mapping[str, str]
    # Widget id -> title, from My Page's grid form; empty when unknown.
    my_page_widgets: Mapping[str, str] = field(default_factory=dict)
    source: Literal["live", "snapshot"] = "snapshot"
    fetched_at: float = field(default=0.0, compare=False)

    # -- serialization -----------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {
            "version": SNAPSHOT_VERSION,
            "filters": {
                filter_id: {
                    "name": option.name,
                    "operators": list(option.operators),
                    "value_types": dict(option.value_types),
                    **(
                        {
                            "values": [
                                {"id": value.id, "name": value.name}
                                for value in option.values
                            ]
                        }
                        if option.values is not None
                        else {}
                    ),
                }
                for filter_id, option in sorted(self.filters.items())
            },
            "columns": dict(sorted(self.columns.items())),
            "sorts": dict(sorted(self.sorts.items())),
            "groups": dict(sorted(self.groups.items())),
            "my_page_widgets": dict(sorted(self.my_page_widgets.items())),
        }

    @classmethod
    def from_json(
        cls, raw: Mapping[str, Any], source: Literal["live", "snapshot"] = "snapshot"
    ) -> OptionCatalogue:
        filters = {
            filter_id: FilterOption(
                id=filter_id,
                name=str(entry["name"]),
                operators=tuple(entry["operators"]),
                value_types=dict(entry.get("value_types", {})),
                values=(
                    tuple(
                        Option(id=str(value["id"]), name=str(value["name"]))
                        for value in entry["values"]
                    )
                    if entry.get("values") is not None
                    else None
                ),
            )
            for filter_id, entry in raw["filters"].items()
        }
        return cls(
            filters=filters,
            columns=dict(raw["columns"]),
            sorts=dict(raw["sorts"]),
            groups=dict(raw["groups"]),
            my_page_widgets=dict(raw.get("my_page_widgets", {})),
            source=source,
        )

    # -- lookups -----------------------------------------------------------

    def filter(self, name: str) -> FilterOption:
        filter_id = _resolve_id(
            name, self.filters, {f.id: f.name for f in self.filters.values()}
        )
        if filter_id is None or filter_id in INTERNAL_FILTERS:
            raise OptionError(f'Work packages can\'t be filtered by "{name}" here.')
        return self.filters[filter_id]

    def column(self, name: str) -> str:
        column_id = _resolve_id(name, self.columns, self.columns)
        if column_id is None:
            raise OptionError(f'The work-package table has no "{name}" column.')
        return column_id

    def group(self, name: str) -> str:
        group_id = _resolve_id(name, self.groups, self.groups)
        if group_id is None:
            raise OptionError(
                f'Work packages can\'t be grouped by "{name}". You can group by: '
                f"{_names(self.groups.values())}."
            )
        return group_id

    def sort(self, name: str, direction: str) -> str:
        fields = {key.rsplit("-", 1)[0]: label for key, label in self.sorts.items()}
        field_names = {
            key: re.sub(r"\s*\((Ascending|Descending)\)$", "", label)
            for key, label in fields.items()
        }
        field_id = _resolve_id(name, fields, field_names)
        if field_id is None or f"{field_id}-{direction}" not in self.sorts:
            raise OptionError(f'Work packages can\'t be sorted by "{name}" here.')
        return field_id

    # -- resolution --------------------------------------------------------

    def resolve_query(self, value: Mapping[str, Any]) -> dict[str, Any]:
        """The same query change with every name turned into the id this
        instance uses; raises OptionError for anything the table lacks."""
        resolved: dict[str, Any] = {}
        if "filters" in value:
            filters = [self.resolve_filter(raw) for raw in value["filters"]]
            fields = [item["field"] for item in filters]
            if len(set(fields)) != len(fields):
                raise OptionError(
                    "A change can set each filter only once; put several values "
                    "in one filter instead."
                )
            resolved["filters"] = filters
        if "remove_filters" in value:
            resolved["remove_filters"] = list(
                dict.fromkeys(self.filter(name).id for name in value["remove_filters"])
            )
        if "sort_by" in value:
            sort = value["sort_by"]
            resolved["sort_by"] = {
                "field": self.sort(sort["field"], sort["direction"]),
                "direction": sort["direction"],
            }
        if "group_by" in value:
            group = value["group_by"]
            resolved["group_by"] = None if group is None else self.group(group)
        return resolved

    def resolve_filter(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        option = self.filter(str(raw["field"]))
        operator = str(raw["operator"])
        if operator not in option.operators:
            raise OptionError(
                f'The {option.name} filter can\'t use "{operator}". It takes: '
                f"{', '.join(option.operators)}."
            )
        values = [str(value) for value in raw.get("values", [])]
        value_type = option.value_types.get(operator)
        return {
            "field": option.id,
            "operator": operator,
            "values": _resolve_values(option, value_type, values),
        }

    def resolve_change(self, change: Mapping[str, Any]) -> dict[str, Any]:
        """A diff with every query and column name resolved; other actions are
        returned unchanged."""
        action = change.get("action")
        if action == COMPOSITE_ACTION and isinstance(change.get("value"), list):
            return {
                **change,
                "value": [self.resolve_change(step) for step in change["value"]],
            }
        if action == QUERY_ACTION and isinstance(change.get("value"), Mapping):
            target = change.get("target")
            if target in FILTER_ONLY_TARGETS:
                extra = set(change["value"]) - {"filters", "remove_filters"}
                if extra:
                    raise OptionError(
                        f"The {PAGE_NAMES[target]} can only be filtered; sorting, "
                        "grouping and columns are set on the work-package table."
                    )
            return {**change, "value": self.resolve_query(change["value"])}
        if action == CALENDAR_VIEW_ACTION and change.get("value") not in CALENDAR_VIEWS:
            raise OptionError(
                f"The calendar shows {' or '.join(CALENDAR_VIEWS)}, "
                f"not {change.get('value')!r}."
            )
        if action == COLUMN_ACTION and isinstance(change.get("target"), str):
            target = change["target"]
            column = self.column(target)
            if WIDGET_COLUMN_ALIASES.get(target) == column:
                return dict(change)
            return {**change, "target": column}
        return dict(change)

    # -- prompt ------------------------------------------------------------

    def prompt_summary(self) -> dict[str, Any]:
        """What the slow-path model may ask for, without anyone's name."""
        filters: dict[str, Any] = {}
        for option in self.filters.values():
            if option.id in INTERNAL_FILTERS:
                continue
            entry: dict[str, Any] = {"name": option.name, "operators": {}}
            for operator in option.operators:
                entry["operators"][operator] = _value_hint(
                    option.value_types.get(operator)
                )
            kinds = {_type_parts(t)[1] for t in option.value_types.values()}
            if (
                option.values is not None
                and not kinds & PRIVATE_VALUE_TYPES
                and len(option.values) <= PROMPT_MAX_VALUES
            ):
                entry["values"] = [value.name for value in option.values]
            elif kinds & PRIVATE_VALUE_TYPES:
                entry["values"] = "a person's name, or 'me'"
            filters[option.id] = entry
        return {
            "filters": filters,
            "sort_fields": {
                key.rsplit("-", 1)[0]: re.sub(r"\s*\((Ascending|Descending)\)$", "", n)
                for key, n in self.sorts.items()
            },
            "group_by": dict(self.groups),
            "columns": dict(self.columns),
            "query_targets": {
                "work_packages": "filters, sort, grouping and columns",
                "calendar": "filters only",
                "board": "filters only",
            },
            "calendar_views": list(CALENDAR_VIEWS),
        }


# -- value resolution ------------------------------------------------------


def _type_parts(value_type: str | None) -> tuple[int | None, str]:
    """("[2]Date") -> (2, "Date"); ("[]Status") -> (None, "Status")."""
    if not value_type:
        return 0, ""
    match = _TYPE.match(value_type)
    if match is None:
        return None, value_type
    count = int(match.group(1)) if match.group(1) else None
    return count, match.group(2)


def _value_hint(value_type: str | None) -> str:
    count, kind = _type_parts(value_type)
    if count == 0:
        return "no value"
    hints = {
        "Integer": "a whole number (for date operators: days)",
        "Float": "a number",
        "Date": "a date YYYY-MM-DD",
        "DateTime": "a date YYYY-MM-DD",
        "Boolean": "true or false",
        "String": "text",
        "WorkPackage": "work package ids",
    }
    hint = hints.get(kind, "one or more of the listed values")
    if count == 2:
        return f"two values (from, to): {hint}"
    return hint


def _resolve_values(
    option: FilterOption, value_type: str | None, values: list[str]
) -> list[str]:
    count, kind = _type_parts(value_type)
    if count == 0:
        if values:
            raise OptionError(f"This use of the {option.name} filter takes no value.")
        return []
    if not values:
        raise OptionError(f"The {option.name} filter needs a value.")
    if (
        count is not None
        and len(values) != count
        and not (count == 2 and len(values) == 1)
    ):
        raise OptionError(
            f"The {option.name} filter takes {count} value{'s' if count > 1 else ''}."
        )
    if any(len(value) > MAX_VALUE_LENGTH for value in values):
        raise OptionError(f"A value for the {option.name} filter is too long.")

    if kind == "String":
        return [value.strip() for value in values]
    if kind == "Integer":
        return [_checked(option, value, _INTEGER, "a whole number") for value in values]
    if kind == "Float":
        return [
            _checked(option, value, _FLOAT, "a number").replace(",", ".")
            for value in values
        ]
    if kind == "Boolean":
        resolved = [BOOLEAN_WORDS.get(value.strip().lower()) for value in values]
        if None in resolved:
            raise OptionError(f"The {option.name} filter takes true or false.")
        return [value for value in resolved if value is not None]
    if kind in ("Date", "DateTime"):
        pattern = _DATE if kind == "Date" else _DATETIME
        # An empty side of a range is open-ended in OpenProject.
        if count == 2 and len(values) == 1:
            values = [values[0], ""]
        return [
            (
                value
                if value == "" and count == 2
                else _checked(option, value, pattern, "a date")
            )
            for value in values
        ]
    if kind == "WorkPackage":
        return [
            _checked(option, value.lstrip("#"), _ID, "a work package id")
            for value in values
        ]
    return list(dict.fromkeys(_resolve_listed(option, kind, value) for value in values))


def _checked(
    option: FilterOption, value: str, pattern: re.Pattern[str], what: str
) -> str:
    value = value.strip()
    if not pattern.fullmatch(value):
        raise OptionError(
            f'"{value}" is not {what}, which the {option.name} filter needs.'
        )
    return value


def _resolve_listed(option: FilterOption, kind: str, value: str) -> str:
    text = value.strip()
    if kind == "User" and _key(text) in ME_WORDS:
        return ME
    if option.values is None:
        if _ID.fullmatch(text):
            return text
        raise OptionError(
            f'I couldn\'t look up the values of the {option.name} filter, so "{text}" '
            "can't be used yet."
        )
    by_id = {item.id: item for item in option.values}
    if text in by_id:
        return text
    matches = _match_names(text, option.values)
    if len(matches) == 1:
        return matches[0].id
    shown = (
        ""
        if kind in PRIVATE_VALUE_TYPES
        else f" Pick one of: {_names(item.name for item in option.values)}."
    )
    if not matches:
        raise OptionError(
            f'There is no {option.name.lower()} called "{text}" here.{shown}'
        )
    raise OptionError(
        f'"{text}" matches several values of {option.name}: '
        f"{_names(item.name for item in matches)}. Which one did you mean?"
    )


def _match_names(text: str, options: Iterable[Option]) -> list[Option]:
    """Exact name first (ignoring case, spacing and punctuation), then the
    singular of a plural ("bugs" -> "Bug"), then a whole-word prefix."""
    options = list(options)
    wanted = _key(text)
    for candidate_key in (wanted, _singular(wanted)):
        exact = [item for item in options if _key(item.name) == candidate_key]
        if exact:
            return exact
    return [
        item
        for item in options
        if wanted and (_key(item.name) + " ").startswith(wanted + " ")
    ]


def _key(text: str) -> str:
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return " ".join(re.sub(r"[^0-9a-z%]+", " ", spaced.lower()).split())


def _singular(text: str) -> str:
    words = text.split(" ")
    last = words[-1]
    if last.endswith("ies") and len(last) > 4:
        last = last[:-3] + "y"
    elif last.endswith(("ses", "xes", "ches", "shes")):
        last = last[:-2]
    elif last.endswith("s") and not last.endswith("ss") and len(last) > 3:
        last = last[:-1]
    return " ".join([*words[:-1], last])


def _resolve_id(
    name: str, ids: Mapping[str, Any], names: Mapping[str, str]
) -> str | None:
    """An id this instance has for `name`: the id itself, an alias, or a
    match on the displayed name ("Finish date" -> dueDate)."""
    name = name.strip()
    if name in ids:
        return name
    for alias in ALIASES.get(name, ()):
        if alias in ids:
            return alias
    wanted = _key(name)
    for candidate in (wanted, _singular(wanted)):
        by_id = [key for key in ids if _key(key) == candidate]
        if len(by_id) == 1:
            return by_id[0]
        by_name = [key for key, label in names.items() if _key(label) == candidate]
        if len(by_name) == 1:
            return by_name[0]
    return None


def _names(names: Iterable[str], limit: int = 15) -> str:
    listed = list(dict.fromkeys(names))
    shown = ", ".join(listed[:limit])
    return shown + (f" and {len(listed) - limit} more" if len(listed) > limit else "")


# -- reading OpenProject ---------------------------------------------------


class ApiClient(Protocol):
    async def get(self, path: str, params: dict | None = None) -> dict: ...

    async def post(self, path: str, body: dict) -> dict: ...


def _last_segment(href: str) -> str:
    return unquote(href.rstrip("/").rsplit("/", 1)[-1])


def _allowed(schema_property: Mapping[str, Any]) -> list[dict[str, Any]]:
    embedded = schema_property.get("_embedded", {}).get("allowedValues")
    return embedded if isinstance(embedded, list) else []


def parse_query_form(
    form: Mapping[str, Any],
) -> tuple[OptionCatalogue, dict[str, str]]:
    """The catalogue described by a `POST /api/v3/queries/form` response, and
    for each filter whose values must be fetched, the href that lists them."""
    schema = form["_embedded"]["schema"]
    columns = {
        str(item["id"]): str(item.get("name") or item["id"])
        for item in _allowed(schema.get("columns", {}))
    }
    sorts = {
        str(item["id"]): str(item.get("name") or item["id"])
        for item in _allowed(schema.get("sortBy", {}))
    }
    groups = {
        str(item["id"]): str(item.get("name") or item["id"])
        for item in _allowed(schema.get("groupBy", {}))
    }

    filters: dict[str, FilterOption] = {}
    value_hrefs: dict[str, str] = {}
    elements = schema["_embedded"]["filtersSchemas"]["_embedded"]["elements"]
    for element in elements:
        allowed_filters = _allowed(element.get("filter", {}))
        if allowed_filters:
            filter_id = str(allowed_filters[0]["id"])
            filter_links = element["filter"].get("_links", {}).get("allowedValues")
            title = (
                filter_links[0].get("title")
                if isinstance(filter_links, list) and filter_links
                else None
            )
        else:
            filter_id = _last_segment(element["_links"]["self"]["href"])
            title = None
        operators: list[str] = []
        value_types: dict[str, str] = {}
        values: tuple[Option, ...] | None = None
        for dependency in element.get("_dependencies", []):
            for operator_href, schema_part in dependency.get(
                "dependencies", {}
            ).items():
                operator = _last_segment(operator_href)
                operators.append(operator)
                value_schema = schema_part.get("values")
                if not isinstance(value_schema, Mapping):
                    continue
                value_types[operator] = str(value_schema.get("type", ""))
                embedded = _allowed(value_schema)
                if embedded and values is None:
                    values = tuple(_option(item) for item in embedded)
                link = value_schema.get("_links", {}).get("allowedValues")
                if isinstance(link, Mapping) and isinstance(link.get("href"), str):
                    value_hrefs.setdefault(filter_id, link["href"])
        filters[filter_id] = FilterOption(
            id=filter_id,
            name=str(title or filter_id),
            operators=tuple(dict.fromkeys(operators)),
            value_types=value_types,
            values=values,
        )
    catalogue = OptionCatalogue(
        filters=filters, columns=columns, sorts=sorts, groups=groups, source="live"
    )
    return catalogue, value_hrefs


def _option(item: Mapping[str, Any]) -> Option:
    name = item.get("name") or item.get("value") or item.get("title")
    if name is None:
        name = item.get("_links", {}).get("self", {}).get("title", item.get("id"))
    return Option(id=str(item.get("id")), name=str(name))


def parse_collection(payload: Mapping[str, Any]) -> tuple[Option, ...]:
    elements = payload.get("_embedded", {}).get("elements", [])
    return tuple(
        _option(item)
        for item in elements[:MAX_VALUES_PER_LIST]
        if isinstance(item, Mapping) and item.get("id") is not None
    )


def form_body(project_id: int | None) -> dict[str, Any]:
    if project_id is None:
        return {}
    return {"_links": {"project": {"href": f"/api/v3/projects/{project_id}"}}}


async def fetch_catalogue(client: ApiClient, project_id: int | None) -> OptionCatalogue:
    """Read the catalogue from OpenProject: the query form, then every value
    list it links to, at the same time. A list that fails to load is left
    unknown; the form itself must load."""
    form = await client.post("/api/v3/queries/form", form_body(project_id))
    catalogue, value_hrefs = parse_query_form(form)
    catalogue = replace(catalogue, my_page_widgets=await fetch_my_page_widgets(client))

    hrefs = sorted(
        {href for href in value_hrefs.values() if href.startswith("/api/v3/")}
    )
    results = await asyncio.gather(
        *(client.get(href) for href in hrefs), return_exceptions=True
    )
    lists: dict[str, tuple[Option, ...]] = {}
    for href, result in zip(hrefs, results, strict=True):
        if isinstance(result, BaseException):
            logger.bind(href=href, error=str(result)).warning(
                "option_values_unavailable"
            )
            continue
        lists[href] = parse_collection(result)

    filters = {
        filter_id: (
            replace(option, values=lists[value_hrefs[filter_id]])
            if filter_id in value_hrefs and value_hrefs[filter_id] in lists
            else option
        )
        for filter_id, option in catalogue.filters.items()
    }
    return replace(catalogue, filters=filters, fetched_at=time.time())


async def fetch_my_page_widgets(client: ApiClient) -> dict[str, str]:
    """The widgets My Page's grid form lets this user add; empty when the form
    cannot be read (the query form is what must load)."""
    try:
        form = await client.post(
            "/api/v3/grids/form", {"_links": {"scope": {"href": MY_PAGE_SCOPE}}}
        )
    except Exception as error:  # noqa: BLE001 - an optional part of the catalogue
        logger.bind(error=str(error)).warning("my_page_widgets_unavailable")
        return {}
    return parse_my_page_widgets(form)


def parse_my_page_widgets(form: Mapping[str, Any]) -> dict[str, str]:
    schema = form.get("_embedded", {}).get("schema", {}).get("widgets", {})
    allowed = schema.get("_embedded", {}).get("allowedValues", [])
    return {
        str(item["identifier"]): MY_PAGE_WIDGET_NAMES.get(
            str(item["identifier"]),
            str(item["identifier"]).replace("_", " ").capitalize(),
        )
        for item in allowed
        if isinstance(item, Mapping) and item.get("identifier")
    }


# -- snapshot and drift ----------------------------------------------------


def load_snapshot(path: Path = SNAPSHOT_PATH) -> OptionCatalogue:
    return OptionCatalogue.from_json(json.loads(path.read_text(encoding="utf-8")))


def merge(catalogues: Iterable[OptionCatalogue]) -> OptionCatalogue:
    """One catalogue with every option any of them has (for a snapshot taken
    over several projects). Values are kept only when they are the same
    list everywhere, so a project's own versions or members never leak in."""
    filters: dict[str, FilterOption] = {}
    columns: dict[str, str] = {}
    sorts: dict[str, str] = {}
    groups: dict[str, str] = {}
    widgets: dict[str, str] = {}
    for catalogue in catalogues:
        for filter_id, option in catalogue.filters.items():
            known = filters.get(filter_id)
            if known is None:
                filters[filter_id] = option
                continue
            filters[filter_id] = replace(
                known,
                operators=tuple(dict.fromkeys((*known.operators, *option.operators))),
                value_types={**option.value_types, **known.value_types},
                values=known.values if known.values == option.values else None,
            )
        columns.update(catalogue.columns)
        sorts.update(catalogue.sorts)
        groups.update(catalogue.groups)
        widgets.update(catalogue.my_page_widgets)
    return OptionCatalogue(
        filters=filters,
        columns=columns,
        sorts=sorts,
        groups=groups,
        my_page_widgets=widgets,
    )


# Value lists a committed snapshot may hold: the same for every project and
# naming no person. Everything else is read live.
SNAPSHOT_VALUE_KINDS = frozenset(
    {"Status", "Type", "Priority", "Role", "ProjectPhaseDefinition", "CustomOption"}
)
GLOBAL_VALUE_LISTS = {
    "status": "/api/v3/statuses",
    "type": "/api/v3/types",
    "priority": "/api/v3/priorities",
}


def for_snapshot(catalogue: OptionCatalogue) -> OptionCatalogue:
    def kinds(option: FilterOption) -> set[str]:
        return {_type_parts(t)[1] for t in option.value_types.values()}

    return replace(
        catalogue,
        source="snapshot",
        fetched_at=0.0,
        filters={
            filter_id: (
                option
                if kinds(option) <= SNAPSHOT_VALUE_KINDS
                else replace(option, values=None)
            )
            for filter_id, option in catalogue.filters.items()
        },
    )


async def with_global_values(
    client: ApiClient, catalogue: OptionCatalogue
) -> OptionCatalogue:
    """Fill statuses, types and priorities from their instance-wide lists."""
    filters = dict(catalogue.filters)
    for filter_id, href in GLOBAL_VALUE_LISTS.items():
        if filter_id in filters:
            filters[filter_id] = replace(
                filters[filter_id], values=parse_collection(await client.get(href))
            )
    return replace(catalogue, filters=filters)


def drift(known: OptionCatalogue, live: OptionCatalogue) -> list[str]:
    """What `live` offers that `known` lacks: filters, operators, values of
    lists both have, columns, sorts and groupings. Custom fields are left
    out, since every project has its own."""
    found: list[str] = []
    for filter_id, option in live.filters.items():
        if filter_id.startswith("customField"):
            continue
        old = known.filters.get(filter_id)
        if old is None:
            found.append(f"filter {filter_id} ({option.name})")
            continue
        found.extend(
            f"operator {operator} on filter {filter_id}"
            for operator in option.operators
            if operator not in old.operators
        )
        if old.values is not None and option.values is not None:
            old_ids = {value.id for value in old.values}
            found.extend(
                f"{option.name.lower()} {value.name} (id {value.id})"
                for value in option.values
                if value.id not in old_ids
            )
    for label, old_map, new_map in (
        ("column", known.columns, live.columns),
        ("sort", known.sorts, live.sorts),
        ("grouping", known.groups, live.groups),
        ("My Page widget", known.my_page_widgets, live.my_page_widgets),
    ):
        found.extend(
            f"{label} {key} ({name})"
            for key, name in new_map.items()
            if key not in old_map and not key.startswith("customField")
        )
    return found


# -- cache -----------------------------------------------------------------


class CatalogueService:
    """The catalogue for each project, read from OpenProject at most once per
    `ttl` seconds. Only a project's first read is waited for: an expired
    catalogue is still returned while a new one is read in the background, and
    requests that arrive during the first read share it. When OpenProject
    cannot be read, the snapshot is used and the read is tried again after
    `retry_after` seconds."""

    def __init__(
        self,
        snapshot: OptionCatalogue,
        ttl: float = 600.0,
        retry_after: float = 60.0,
    ) -> None:
        self.snapshot = snapshot
        self._ttl = ttl
        self._retry_after = retry_after
        self._cache: dict[int | None, tuple[float, OptionCatalogue]] = {}
        self._loading: dict[int | None, asyncio.Task[OptionCatalogue]] = {}
        self._reported: set[str] = set()

    def cached(self, project_id: int | None) -> OptionCatalogue | None:
        entry = self._cache.get(project_id)
        if entry is not None and entry[0] > time.monotonic():
            return entry[1]
        return None

    async def get(self, client: ApiClient, project_id: int | None) -> OptionCatalogue:
        entry = self._cache.get(project_id)
        if entry is not None:
            if entry[0] <= time.monotonic():
                self.warm(client, project_id)
            return entry[1]
        self.warm(client, project_id)
        return await asyncio.shield(self._loading[project_id])

    def warm(self, client: ApiClient, project_id: int | None) -> None:
        """Start reading the catalogue in the background unless a fresh one is
        cached or a read is under way."""
        if self.cached(project_id) is None and project_id not in self._loading:
            self._loading[project_id] = asyncio.create_task(
                self._load(client, project_id)
            )

    async def _load(self, client: ApiClient, project_id: int | None) -> OptionCatalogue:
        start = time.perf_counter()
        try:
            catalogue = await fetch_catalogue(client, project_id)
            expires = time.monotonic() + self._ttl
            self._report_drift(catalogue)
            logger.bind(
                project_id=project_id,
                filters=len(catalogue.filters),
                ms=round((time.perf_counter() - start) * 1000, 2),
            ).info("option_catalogue_loaded")
        except Exception as error:  # noqa: BLE001 - any failure falls back
            catalogue = self.snapshot
            expires = time.monotonic() + self._retry_after
            logger.bind(project_id=project_id, error=str(error)).warning(
                "option_catalogue_snapshot_used"
            )
        finally:
            self._loading.pop(project_id, None)
        self._cache[project_id] = (expires, catalogue)
        return catalogue

    def _report_drift(self, catalogue: OptionCatalogue) -> None:
        new = [
            item
            for item in drift(self.snapshot, catalogue)
            if item not in self._reported
        ]
        if new:
            self._reported.update(new)
            logger.bind(new_options=new).warning("option_catalogue_drift")
