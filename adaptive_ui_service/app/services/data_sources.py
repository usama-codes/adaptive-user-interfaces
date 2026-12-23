# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""What each data source and action of a component needs (T6.4, T7.1).

``component_spec.SOURCES`` says which names a spec may use; this registry says
where they are read and who may read them. The rules mirror OpenProject's own
visibility checks. OpenProject still enforces them on every read, because a
component loads its data in the user's own session.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass, field
from itertools import product
from typing import Any

from adaptive_ui_service.app.models.component_spec import (
    ACTION_SOURCE,
    ACTIONS,
    SOURCES,
)
from adaptive_ui_service.app.services.permissions_service import ProjectAccess

CURRENT_PROJECT = "current_project"
ALL_PROJECTS = "all_projects"

PROJECT_FILTERS = frozenset({"project", "subprojectId"})


@dataclass(frozen=True)
class Requirement:
    """Permission sets of which the user must hold at least one completely.

    The first set is the usual one; it is named in a refusal when several sets
    are equally close.
    """

    alternatives: tuple[frozenset[str], ...] = (frozenset(),)

    def missing(self, permissions: Collection[str]) -> frozenset[str]:
        held = frozenset(permissions)
        return min((needed - held for needed in self.alternatives), key=len)

    def __and__(self, other: Requirement) -> Requirement:
        return Requirement(
            tuple(a | b for a, b in product(self.alternatives, other.alternatives))
        )

    def __or__(self, other: Requirement) -> Requirement:
        return Requirement(self.alternatives + other.alternatives)


def one_of(*permissions: str) -> Requirement:
    return Requirement(tuple(frozenset({name}) for name in permissions))


@dataclass(frozen=True)
class DataSource:
    """``project_endpoint`` reads one project; without it, ``endpoint`` takes a
    ``project`` filter."""

    endpoint: str
    requirement: Requirement = Requirement()
    project_endpoint: str | None = None
    fields: dict[str, Requirement] = field(default_factory=dict)
    # Filters that need the permission unless they only name the user themselves.
    other_user_filters: dict[str, Requirement] = field(default_factory=dict)
    reads_projects: bool = True


SPENT_TIME = one_of("view_time_entries", "view_own_time_entries")
LABOR_COSTS = SPENT_TIME & one_of("view_hourly_rates", "view_own_hourly_rate")
MATERIAL_COSTS = one_of("view_cost_entries", "view_own_cost_entries") & one_of(
    "view_cost_rates"
)

DATA_SOURCES: dict[str, DataSource] = {
    "work_packages": DataSource(
        endpoint="/api/v3/work_packages",
        project_endpoint="/api/v3/projects/{project_id}/work_packages",
        requirement=one_of("view_work_packages"),
        fields={
            "spentTime": SPENT_TIME,
            "laborCosts": LABOR_COSTS,
            "materialCosts": MATERIAL_COSTS,
            "overallCosts": LABOR_COSTS | MATERIAL_COSTS,
        },
        other_user_filters={"watcher": one_of("view_work_package_watchers")},
    ),
    "time_entries": DataSource(
        endpoint="/api/v3/time_entries",
        requirement=SPENT_TIME,
    ),
    "meetings": DataSource(
        endpoint="/api/v3/meetings",
        requirement=one_of("view_meetings"),
    ),
    "versions": DataSource(
        endpoint="/api/v3/versions",
        project_endpoint="/api/v3/projects/{project_id}/versions",
        requirement=one_of("view_work_packages", "manage_versions"),
    ),
    "project_members": DataSource(
        endpoint="/api/v3/memberships",
        requirement=one_of("view_members", "manage_members"),
    ),
    "news": DataSource(
        endpoint="/api/v3/news",
        requirement=one_of("view_news"),
    ),
    "current_user": DataSource(endpoint="/api/v3/users/me", reads_projects=False),
}


@dataclass(frozen=True)
class ActionRule:
    """How an action writes to OpenProject, and who may do it."""

    method: str
    endpoint: str
    requirement: Requirement


_WORK_PACKAGE = "/api/v3/work_packages/{work_package_id}"
_EDIT = one_of("edit_work_packages")

ACTION_RULES: dict[str, ActionRule] = {
    "change_status": ActionRule(
        "PATCH",
        _WORK_PACKAGE,
        one_of("edit_work_packages", "change_work_package_status"),
    ),
    "change_assignee": ActionRule("PATCH", _WORK_PACKAGE, _EDIT),
    "change_start_date": ActionRule("PATCH", _WORK_PACKAGE, _EDIT),
    "change_finish_date": ActionRule("PATCH", _WORK_PACKAGE, _EDIT),
    "change_progress": ActionRule("PATCH", _WORK_PACKAGE, _EDIT),
    "log_time": ActionRule(
        "POST", "/api/v3/time_entries", one_of("log_time", "log_own_time")
    ),
    # The endpoint checks this one alone, unlike a comment sent with an edit.
    "add_comment": ActionRule(
        "POST", f"{_WORK_PACKAGE}/activities", one_of("add_work_package_comments")
    ),
}


@dataclass(frozen=True)
class Violation:
    """Why a spec is refused. ``missing`` is empty for a project the user is not in."""

    reason: str
    missing: tuple[str, ...] = ()


def spec_violation(spec: dict[str, Any], access: ProjectAccess) -> Violation | None:
    """The first reason this user may not read or edit what a schema-valid spec
    asks for."""
    source_name = spec["source"]["name"]
    source = DATA_SOURCES[source_name]
    if not source.reads_projects:
        return None

    named, narrowed = _named_projects(spec)
    for value in sorted(named):
        if not _is_member(value, access):
            return Violation(f"Project {value!r} is not one the user is a member of.")

    needs = _requirements(spec, source, access.user_id)
    projects = {int(value) for value in narrowed}
    if spec["source"].get("scope", CURRENT_PROJECT) == CURRENT_PROJECT:
        if access.project_id not in access.permissions_by_project:
            return Violation("The user is not a member of the current project.")
        projects.add(access.project_id)

    if projects:
        for project_id in sorted(projects):
            missing = _missing(needs, access.permissions_by_project[project_id])
            if missing:
                return _missing_permissions(source_name, missing, project_id)
        return None

    return _violation_in_every_project(source_name, needs, access)


def missing_for(
    source_name: str,
    fields: Iterable[str],
    access: ProjectAccess,
    scope: str,
    actions: Iterable[str] = (),
) -> list[str]:
    """The permissions the user lacks to read these fields and use these actions."""
    source = DATA_SOURCES[source_name]
    if not source.reads_projects:
        return []
    needs = [source.requirement]
    needs += [source.fields[name] for name in fields if name in source.fields]
    needs += [ACTION_RULES[name].requirement for name in actions]
    held = _permission_sets(access, scope) or [frozenset()]
    return min((_missing(needs, permissions) for permissions in held), key=len)


def available_actions(
    access: ProjectAccess, scope: str = CURRENT_PROJECT
) -> tuple[str, ...]:
    """The actions a spec with this scope may offer, for the prompt."""
    readable = DATA_SOURCES[ACTION_SOURCE].requirement
    return tuple(
        name
        for name in ACTIONS
        if any(
            not (readable & ACTION_RULES[name].requirement).missing(permissions)
            for permissions in _permission_sets(access, scope)
        )
    )


def available_sources(
    access: ProjectAccess, scope: str = CURRENT_PROJECT
) -> dict[str, dict[str, Any]]:
    """The sources and names a spec with this scope may use, for the prompt.

    ``own_user_filters`` lists the filters that may only take the value ``me``.
    """
    permission_sets = _permission_sets(access, scope)
    available: dict[str, dict[str, Any]] = {}

    for name, source in DATA_SOURCES.items():
        definition = SOURCES[name]
        readable = [
            permissions
            for permissions in permission_sets
            if not source.requirement.missing(permissions)
        ]
        if source.reads_projects and not readable:
            continue

        def allowed(requirement: Requirement, held: list = readable) -> bool:
            return any(not requirement.missing(permissions) for permissions in held)

        available[name] = {
            "fields": [
                field_name
                for field_name in definition.fields
                if field_name not in source.fields or allowed(source.fields[field_name])
            ],
            "filters": list(definition.filters),
            "own_user_filters": [
                filter_name
                for filter_name, requirement in source.other_user_filters.items()
                if not allowed(requirement)
            ],
            "sorts": list(definition.sorts),
            "blocks": list(definition.blocks),
            "custom_fields": definition.custom_fields,
        }

    return available


def _named_projects(spec: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Every project the filters name, and those the component reads from."""
    named: set[str] = set()
    narrowed: set[str] = set()
    for item in spec["source"].get("filters", []):
        if item["field"] in PROJECT_FILTERS:
            named.update(item["values"])
            if item["operator"] == "=":
                narrowed.update(item["values"])
    return named, narrowed


def _is_member(value: str, access: ProjectAccess) -> bool:
    # Names are refused: another project may have the same one.
    return (
        value.isascii()
        and value.isdigit()
        and int(value) in access.permissions_by_project
    )


def _requirements(
    spec: dict[str, Any], source: DataSource, user_id: int
) -> list[Requirement]:
    needs = [source.requirement]
    needs.extend(
        source.fields[name] for name in _fields_read(spec) if name in source.fields
    )
    own_values = {"me", str(user_id)}
    needs.extend(
        source.other_user_filters[item["field"]]
        for item in spec["source"].get("filters", [])
        if item["field"] in source.other_user_filters
        and not own_values.issuperset(item["values"])
    )
    needs.extend(
        ACTION_RULES[item["type"]].requirement for item in spec.get("actions", [])
    )
    return needs


def _fields_read(spec: dict[str, Any]) -> Iterator[str]:
    """Every attribute the spec reads, including ones it does not list as a column."""
    yield from (item["field"] for item in spec["fields"])
    yield from (item["field"] for item in spec["source"].get("filters", []))
    yield from (item["field"] for item in spec["source"].get("sort", []))
    for block, keys in (
        ("chart", ("group_by", "measure_field")),
        ("card", ("field",)),
        ("board", ("column_field",)),
    ):
        config = spec.get(block, {})
        yield from (config[key] for key in keys if key in config)


def _missing(needs: Iterable[Requirement], permissions: Collection[str]) -> list[str]:
    return sorted(frozenset().union(*(need.missing(permissions) for need in needs)))


def _missing_permissions(
    source_name: str, missing: list[str], project_id: int
) -> Violation:
    return Violation(
        f"Missing permissions for {source_name} in project {project_id}: "
        f"{', '.join(missing)}.",
        tuple(missing),
    )


def _violation_in_every_project(
    source_name: str, needs: list[Requirement], access: ProjectAccess
) -> Violation | None:
    """Across projects, one where everything is readable is enough: OpenProject
    leaves out the rows and values the user may not see in the others."""
    if not access.permissions_by_project:
        return Violation("The user is not a member of any project.")
    missing_by_project = {
        project_id: _missing(needs, permissions)
        for project_id, permissions in access.permissions_by_project.items()
    }
    closest = min(missing_by_project, key=lambda pid: len(missing_by_project[pid]))
    if not missing_by_project[closest]:
        return None
    return _missing_permissions(source_name, missing_by_project[closest], closest)


def _permission_sets(access: ProjectAccess, scope: str) -> list[frozenset[str]]:
    if scope == ALL_PROJECTS:
        return list(access.permissions_by_project.values())
    permissions = access.permissions_by_project.get(access.project_id)
    return [] if permissions is None else [permissions]
