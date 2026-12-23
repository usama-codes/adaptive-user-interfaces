# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""The filters each component data source takes, and the values they accept (T6.2).

Work packages use the option catalogue read from OpenProject. The other sources have
no form that lists their filters, so ``_FILTERS`` copies them from OpenProject's own
filter classes. Both resolve names to ids the same way.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from adaptive_ui_service.app.models.component_spec import SOURCES
from adaptive_ui_service.app.services.option_catalogue import (
    FilterOption,
    Option,
    OptionCatalogue,
    OptionError,
)
from adaptive_ui_service.app.services.permissions_service import ProjectAccess

WORK_PACKAGES = "work_packages"
CUSTOM_FIELD_PREFIX = "customField"

_RELATIVE_PAST = {">t-": "[1]Integer", "<t-": "[1]Integer", "t-": "[1]Integer"}
_RELATIVE_FUTURE = {"<t+": "[1]Integer", ">t+": "[1]Integer", "t+": "[1]Integer"}
_NO_VALUE: tuple[str, ...] = ("*", "!*")


def _dates(kind: str) -> dict[str, str]:
    return {
        "=d": f"[1]{kind}",
        "<>d": f"[2]{kind}",
        ">d": f"[1]{kind}",
        "<d": f"[1]{kind}",
    }


def _filter(
    name: str,
    value_types: Mapping[str, str],
    no_value: tuple[str, ...] = (),
    values: tuple[Option, ...] | None = None,
) -> FilterOption:
    return FilterOption(
        id=name,
        name=name,
        operators=(*value_types, *no_value),
        value_types=value_types,
        values=values,
    )


def _listed(name: str, kind: str, *, optional: bool = True) -> FilterOption:
    return _filter(
        name,
        {"=": f"[]{kind}", "!": f"[]{kind}"},
        _NO_VALUE if optional else (),
    )


def _choice(name: str, values: Mapping[str, str]) -> FilterOption:
    return _filter(
        name,
        {"=": "[]Choice", "!": "[]Choice"},
        values=tuple(Option(id=key, name=label) for key, label in values.items()),
    )


def _timestamp(name: str) -> FilterOption:
    return _filter(name, {**_RELATIVE_PAST, **_dates("DateTime")}, ("t", "w"))


_PROJECT = _listed("project", "Project", optional=False)

_FILTERS: dict[str, tuple[FilterOption, ...]] = {
    "time_entries": (
        _listed("activity", "Activity"),
        _timestamp("createdAt"),
        _filter("ongoing", {"=": "[1]Boolean", "!": "[1]Boolean"}),
        _PROJECT,
        _filter(
            "spentOn",
            {**_RELATIVE_PAST, **_RELATIVE_FUTURE, **_dates("Date")},
            ("t", "w"),
        ),
        _timestamp("updatedAt"),
        _listed("user", "User"),
    ),
    "meetings": (
        _listed("attendedUser", "User"),
        _filter("author", {"=": "[]User"}),
        _filter("datesInterval", {"<>d": "[2]Date"}),
        _listed("invitedUser", "User"),
        _PROJECT,
        _choice(
            "state",
            {
                "0": "Open",
                "1": "Draft",
                "3": "In progress",
                "4": "Cancelled",
                "5": "Closed",
            },
        ),
        _filter("time", {}, ("upcoming", "past")),
        _filter("title", {"~": "[1]String", "!~": "[1]String"}),
        # Whether the meeting belongs to a series.
        _filter("type", {"=": "[1]Boolean", "!": "[1]Boolean"}),
    ),
    "versions": (
        _filter(
            "name",
            {"=": "[]String", "~": "[1]String", "!": "[]String", "!~": "[1]String"},
        ),
        _choice(
            "sharing",
            {
                "none": "Not shared",
                "descendants": "With subprojects",
                "hierarchy": "With project hierarchy",
                "tree": "With project tree",
                "system": "With all projects",
            },
        ),
        _choice("status", {"open": "Open", "locked": "Locked", "closed": "Closed"}),
    ),
    "project_members": (
        _timestamp("createdAt"),
        _listed("group", "Group"),
        _filter(
            "name",
            {"=": "[]String", "~": "[1]String", "!": "[]String", "!~": "[1]String"},
        ),
        _listed("principal", "User"),
        _PROJECT,
        _listed("role", "Role"),
        _choice(
            "status",
            {
                "active": "Active",
                "registered": "Registered",
                "locked": "Locked",
                "invited": "Invited",
            },
        ),
        _timestamp("updatedAt"),
    ),
    "news": (_PROJECT,),
    "current_user": (),
}


def source_options(
    source: str, catalogue: OptionCatalogue, access: ProjectAccess
) -> OptionCatalogue:
    """The names a spec may use for this source, with the values known here.

    Projects are the user's own; people and roles come from the work-package filters.
    """
    projects = tuple(
        Option(id=str(project_id), name=name or str(project_id))
        for project_id, name in access.project_names.items()
        if project_id in access.permissions_by_project
    )
    if source == WORK_PACKAGES:
        filters = {
            name: option
            for name, option in catalogue.filters.items()
            if name in SOURCES[source].filters or name.startswith(CUSTOM_FIELD_PREFIX)
        }
    else:
        filters = {option.id: option for option in _FILTERS[source]}

    known = {
        "user": _values(catalogue, "assignee"),
        "attendedUser": _values(catalogue, "assignee"),
        "author": _values(catalogue, "author"),
        "invitedUser": _values(catalogue, "assignee"),
        "principal": _values(catalogue, "assignee"),
        "role": _values(catalogue, "assignedToRole"),
        "project": projects,
        "subprojectId": projects,
    }
    for name, values in known.items():
        if name in filters and values is not None:
            filters[name] = replace(filters[name], values=values)

    custom = source == WORK_PACKAGES
    return OptionCatalogue(
        filters=filters,
        columns=_custom_fields(catalogue.columns) if custom else {},
        sorts=dict(catalogue.sorts) if custom else {},
        groups=_custom_fields(catalogue.groups) if custom else {},
        source=catalogue.source,
    )


def resolve_spec(
    spec: dict[str, Any], catalogue: OptionCatalogue, access: ProjectAccess
) -> dict[str, Any]:
    """A schema-valid spec with every filter value turned into this instance's id.

    Raises OptionError for a filter, value or custom field that does not exist here.
    """
    source = spec["source"]
    options = source_options(source["name"], catalogue, access)

    filters = [options.resolve_filter(item) for item in source.get("filters", [])]
    if len({item["field"] for item in filters}) != len(filters):
        raise OptionError(
            "A component can use each filter only once; put several values in one "
            "filter instead."
        )
    for name in _custom_fields_used(spec):
        if name not in options.columns:
            raise OptionError(f'Work packages have no "{name}" field here.')
    if source["name"] == WORK_PACKAGES:
        for item in source.get("sort", []):
            options.sort(item["field"], item["direction"])

    return {
        **spec,
        "source": {**source, **({"filters": filters} if "filters" in source else {})},
    }


def _values(catalogue: OptionCatalogue, name: str) -> tuple[Option, ...] | None:
    option = catalogue.filters.get(name)
    return option.values if option is not None else None


def _custom_fields(names: Mapping[str, str]) -> dict[str, str]:
    return {
        name: label
        for name, label in names.items()
        if name.startswith(CUSTOM_FIELD_PREFIX)
    }


def _custom_fields_used(spec: dict[str, Any]) -> list[str]:
    names = [item["field"] for item in spec["fields"]]
    names += [
        spec[block][key]
        for block, key in (("chart", "group_by"), ("board", "column_field"))
        if block in spec
    ]
    return [name for name in names if name.startswith(CUSTOM_FIELD_PREFIX)]
