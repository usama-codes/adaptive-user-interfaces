# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import copy
import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.component_spec import ACTIONS, SOURCES
from adaptive_ui_service.app.services import permissions_service
from adaptive_ui_service.app.services.data_sources import (
    ACTION_RULES,
    DATA_SOURCES,
    available_actions,
    available_sources,
)
from adaptive_ui_service.app.services.governance_service import (
    PROJECT_REJECTED_MESSAGE,
    check_component_permissions,
    govern,
    validate_component_spec,
)
from adaptive_ui_service.app.services.permissions_service import (
    PermissionSet,
    ProjectAccess,
)

ROOT = Path(__file__).parents[2]
EXAMPLES = {
    path.stem: json.loads(path.read_text(encoding="utf-8"))
    for path in sorted(
        (ROOT / "adaptive_ui_service/schemas/component_examples").glob("*.json")
    )
}

USER = 14
HERE = 5
OTHER = 10
FOREIGN = 99

# What each source needs, written out so a changed rule has to be changed twice.
ALLOWED = {
    "work_packages": [{"view_work_packages"}],
    "time_entries": [{"view_time_entries"}, {"view_own_time_entries"}],
    "meetings": [{"view_meetings"}],
    "versions": [{"view_work_packages"}, {"manage_versions"}],
    "project_members": [{"view_members"}, {"manage_members"}],
    "news": [{"view_news"}],
    "current_user": [set()],
}
EVERYTHING = {
    "view_work_packages",
    "view_time_entries",
    "view_meetings",
    "view_members",
    "view_news",
    "view_hourly_rates",
    "view_cost_entries",
    "view_cost_rates",
    "view_work_package_watchers",
}
FIRST_FIELD = {name: next(iter(source.fields)) for name, source in SOURCES.items()}


def access(
    here: set[str] | None = None,
    other: set[str] | None = None,
    project_id: int | None = HERE,
) -> ProjectAccess:
    projects = {HERE: here, OTHER: other}
    return ProjectAccess(
        user_id=USER,
        project_id=project_id,
        permissions_by_project={
            pid: frozenset(held) for pid, held in projects.items() if held is not None
        },
    )


def spec(source: str = "work_packages", **source_options: Any) -> dict[str, Any]:
    return {
        "spec_version": 1,
        "id": "a-component",
        "page": "project_overview",
        "slot": "page_top",
        "title": "A component",
        "block": "list",
        "source": {"name": source, **source_options},
        "fields": [{"field": FIRST_FIELD[source]}],
        "actions": [],
    }


def where(field: str, operator: str, *values: str) -> list[dict[str, Any]]:
    return [{"field": field, "operator": operator, "values": list(values)}]


def passes(component: dict[str, Any], user: ProjectAccess) -> bool:
    schema = validate_component_spec(component)
    assert schema.passed, schema.reason
    return check_component_permissions(component, user).passed


def proposal(component: dict[str, Any]) -> Capability:
    return Capability(
        capability_id="generated_component",
        name=component["title"],
        description="A generated component.",
        category="component",
        required_permissions=[],
        ui_change={
            "action": "add_component",
            "target": component["id"],
            "value": component,
        },
    )


def permission_set(user: ProjectAccess) -> PermissionSet:
    return PermissionSet(
        user_id=user.user_id,
        project_id=user.project_id or 0,
        permissions=sorted(
            user.permissions_by_project.get(user.project_id, frozenset())
        ),
    )


def test_the_registry_covers_the_spec_sources_and_names_only_their_fields() -> None:
    assert set(DATA_SOURCES) == set(SOURCES) == set(ALLOWED)
    for name, source in DATA_SOURCES.items():
        assert set(source.fields) <= set(SOURCES[name].fields)
        assert set(source.other_user_filters) <= set(SOURCES[name].filters)
        assert source.endpoint.startswith("/api/v3/")


def test_every_permission_exists_in_openproject() -> None:
    files = [
        ROOT / "config/initializers/permissions.rb",
        ROOT / "modules/costs/lib/costs/engine.rb",
        ROOT / "modules/meeting/lib/open_project/meeting/engine.rb",
    ]
    defined = {
        name
        for path in files
        for name in re.findall(r"permission :(\w+),", path.read_text(encoding="utf-8"))
    }
    used = {
        name
        for source in DATA_SOURCES.values()
        for requirement in (
            source.requirement,
            *source.fields.values(),
            *source.other_user_filters.values(),
        )
        for alternative in requirement.alternatives
        for name in alternative
    }
    used |= {
        name
        for rule in ACTION_RULES.values()
        for alternative in rule.requirement.alternatives
        for name in alternative
    }

    assert used <= defined


@pytest.mark.parametrize(
    ("source", "held"),
    [(source, held) for source, options in ALLOWED.items() for held in options],
)
def test_a_user_with_the_permission_may_read_the_source(
    source: str, held: set[str]
) -> None:
    assert passes(spec(source), access(here=held))
    assert passes(spec(source, scope="all_projects"), access(other=held))


@pytest.mark.parametrize(
    "source", [name for name, options in ALLOWED.items() if set() not in options]
)
def test_a_user_without_the_permission_is_refused(source: str) -> None:
    held = EVERYTHING | {"manage_versions", "manage_members", "view_own_time_entries"}
    held -= set().union(*ALLOWED[source])

    assert not passes(spec(source), access(here=held))
    assert not passes(spec(source, scope="all_projects"), access(here=held))


@pytest.mark.parametrize("source", sorted(set(ALLOWED) - {"current_user"}))
def test_a_non_member_is_refused(source: str) -> None:
    assert not passes(spec(source), access(other=EVERYTHING))
    assert not passes(spec(source), access(here=EVERYTHING, project_id=None))
    assert not passes(spec(source, scope="all_projects"), access())


def test_anyone_may_show_their_own_account() -> None:
    assert passes(spec("current_user"), access(project_id=None))


@pytest.mark.parametrize("name", sorted(EXAMPLES))
def test_the_examples_pass_for_a_full_member_only(name: str) -> None:
    may_edit = {"edit_work_packages", "log_time", "add_work_package_comments"}

    assert passes(EXAMPLES[name], access(here=EVERYTHING | may_edit))
    assert passes(EXAMPLES[name], access(here=EVERYTHING)) is (
        EXAMPLES[name]["actions"] == []
    )
    assert not passes(EXAMPLES[name], access())


@pytest.mark.parametrize(
    ("field", "allowed", "refused"),
    [
        (
            "spentTime",
            [{"view_time_entries"}, {"view_own_time_entries"}],
            [set(), {"view_cost_rates"}],
        ),
        (
            "laborCosts",
            [
                {"view_time_entries", "view_hourly_rates"},
                {"view_own_time_entries", "view_own_hourly_rate"},
            ],
            [
                {"view_time_entries"},
                {"view_hourly_rates"},
                {"view_cost_entries", "view_cost_rates"},
            ],
        ),
        (
            "materialCosts",
            [
                {"view_cost_entries", "view_cost_rates"},
                {"view_own_cost_entries", "view_cost_rates"},
            ],
            [
                {"view_cost_entries"},
                {"view_cost_rates"},
                {"view_time_entries", "view_hourly_rates"},
            ],
        ),
        (
            "overallCosts",
            [
                {"view_time_entries", "view_hourly_rates"},
                {"view_cost_entries", "view_cost_rates"},
            ],
            [
                set(),
                {"view_time_entries", "view_cost_rates"},
                {"view_cost_entries", "view_hourly_rates"},
            ],
        ),
    ],
)
def test_restricted_fields_need_their_own_permissions(
    field: str, allowed: list[set[str]], refused: list[set[str]]
) -> None:
    component = spec()
    component["fields"].append({"field": field})

    for held in allowed:
        assert passes(component, access(here={"view_work_packages"} | held)), held
    for held in refused:
        assert not passes(component, access(here={"view_work_packages"} | held)), held


def test_permissions_from_two_projects_do_not_add_up() -> None:
    component = spec(scope="all_projects")
    component["fields"].append({"field": "spentTime"})

    assert not passes(
        component, access(here={"view_work_packages"}, other={"view_time_entries"})
    )


@pytest.mark.parametrize(
    "layout",
    [
        {"block": "card", "card": {"mode": "sum", "field": "spentTime"}},
        {
            "block": "chart",
            "chart": {
                "type": "bar",
                "group_by": "status",
                "measure": "sum",
                "measure_field": "spentTime",
            },
        },
    ],
)
def test_a_summed_field_is_checked_even_when_it_is_not_listed(
    layout: dict[str, Any],
) -> None:
    component = {**spec(), **layout}

    assert not passes(component, access(here={"view_work_packages"}))
    assert passes(component, access(here={"view_work_packages", "view_time_entries"}))


@pytest.mark.parametrize(
    ("values", "held", "allowed"),
    [
        (["me"], set(), True),
        ([str(USER)], set(), True),
        (["7"], set(), False),
        (["me", "7"], set(), False),
        (["7"], {"view_work_package_watchers"}, True),
    ],
)
def test_watching_other_people_needs_a_permission(
    values: list[str], held: set[str], allowed: bool
) -> None:
    component = spec(filters=where("watcher", "=", *values))

    assert passes(component, access(here={"view_work_packages"} | held)) is allowed


@pytest.mark.parametrize("scope", ["current_project", "all_projects"])
@pytest.mark.parametrize("field", ["project", "subprojectId"])
@pytest.mark.parametrize("operator", ["=", "!"])
@pytest.mark.parametrize(
    "values", [[str(FOREIGN)], [str(HERE), str(FOREIGN)], ["Secret project"], ["-1"]]
)
def test_naming_a_project_the_user_is_not_in_is_refused(
    scope: str, field: str, operator: str, values: list[str]
) -> None:
    component = spec(scope=scope, filters=where(field, operator, *values))

    assert not passes(component, access(here=EVERYTHING, other=EVERYTHING))


@pytest.mark.parametrize("scope", ["current_project", "all_projects"])
def test_a_named_project_needs_the_permission_in_that_project(scope: str) -> None:
    component = spec(scope=scope, filters=where("project", "=", str(OTHER)))
    held = {"view_work_packages"}

    assert passes(component, access(here=held, other=held))
    assert not passes(component, access(here=held, other={"view_meetings"}))


def test_excluding_a_project_does_not_need_its_permissions() -> None:
    component = spec(scope="all_projects", filters=where("project", "!", str(OTHER)))

    assert passes(component, access(here={"view_work_packages"}, other=set()))


@pytest.mark.parametrize(
    "change",
    [
        {"source": {"name": "users"}},
        {"source": {"name": "roles"}},
        {"source": {"name": "current_user"}, "fields": [{"field": "admin"}]},
        {"source": {"name": "project_members"}, "fields": [{"field": "email"}]},
        {"source": {"name": "time_entries"}, "fields": [{"field": "hourlyRate"}]},
        {"source": {"name": "work_packages", "endpoint": "/api/v3/configuration"}},
    ],
)
def test_admin_data_is_refused_before_the_permission_gate(
    change: dict[str, Any],
) -> None:
    decision = govern(
        proposal({**spec(), **change}),
        permission_set(access(here=EVERYTHING)),
        access(here=EVERYTHING),
    )

    assert not decision.approved
    assert "Schema validation failed" in decision.reasons[0]


def test_govern_refuses_the_whole_spec_and_never_changes_it() -> None:
    component = spec()
    component["fields"].append({"field": "materialCosts"})
    capability = proposal(component)
    before = copy.deepcopy(capability)
    user = access(here={"view_work_packages", "view_cost_entries"})

    decision = govern(capability, permission_set(user), user)

    assert decision.status == "rejected"
    assert '"View cost rates"' in decision.message
    assert "View cost entries" not in decision.message
    assert capability == before


def test_govern_does_not_reveal_a_project_the_user_is_not_in() -> None:
    user = access(here=EVERYTHING)
    component = spec(filters=where("project", "=", str(FOREIGN)))

    decision = govern(proposal(component), permission_set(user), user)

    assert decision.message == PROJECT_REJECTED_MESSAGE


def test_govern_approves_an_allowed_component() -> None:
    user = access(here=EVERYTHING)

    assert govern(proposal(spec()), permission_set(user), user).approved


def test_govern_refuses_a_component_without_project_access() -> None:
    user = access(here=EVERYTHING)

    assert not govern(proposal(spec()), permission_set(user)).approved


def test_govern_checks_a_component_inside_a_composite() -> None:
    component = spec("meetings")
    step = proposal(component).ui_change
    hide = {"action": "set_column_visibility", "target": "type", "value": False}
    composite = proposal(component).model_copy(
        update={
            "ui_change": {
                "action": "composite",
                "target": "view",
                "value": [hide, step],
            }
        }
    )
    refused = access(here={"view_work_packages"})
    allowed = access(here={"view_work_packages", "view_meetings"})

    assert not govern(composite, permission_set(refused), refused).approved
    assert govern(composite, permission_set(allowed), allowed).approved


def test_available_sources_lists_only_what_the_user_may_read() -> None:
    sources = available_sources(access(here={"view_work_packages"}))

    assert set(sources) == {"work_packages", "versions", "current_user"}
    work_packages = sources["work_packages"]
    assert "subject" in work_packages["fields"]
    assert not {"spentTime", "laborCosts", "materialCosts", "overallCosts"} & set(
        work_packages["fields"]
    )
    assert work_packages["own_user_filters"] == ["watcher"]


def test_available_sources_depends_on_the_scope() -> None:
    user = access(here=set(), other={"view_meetings"})

    assert "meetings" not in available_sources(user)
    assert "meetings" in available_sources(user, "all_projects")
    assert set(available_sources(access())) == {"current_user"}


@pytest.mark.parametrize("scope", ["current_project", "all_projects"])
@pytest.mark.parametrize(
    "held", [set(), {"view_work_packages"}, {"view_own_time_entries"}, EVERYTHING]
)
def test_the_gate_agrees_with_the_available_sources(scope: str, held: set[str]) -> None:
    user = access(here=held)
    offered = available_sources(user, scope)

    for name, definition in SOURCES.items():
        for field in definition.fields:
            component = spec(name, scope=scope)
            component["fields"] = [{"field": field}]
            expected = name in offered and field in offered[name]["fields"]
            assert passes(component, user) is expected, (name, field)


@pytest.mark.asyncio
@respx.mock
async def test_project_access_covers_every_membership() -> None:
    def membership(project_id: int, *role_ids: int) -> dict[str, Any]:
        return {
            "_links": {
                "project": {
                    "href": f"/api/v3/projects/{project_id}",
                    "title": f"Project {project_id}",
                }
            },
            "_embedded": {"roles": [{"id": role_id} for role_id in role_ids]},
        }

    memberships = respx.get("http://testserver/api/v3/memberships").mock(
        return_value=httpx.Response(
            200,
            json={
                "_embedded": {
                    "elements": [membership(HERE, 3), membership(OTHER, 3, 7)]
                }
            },
        )
    )
    member = respx.get("http://testserver/api/v3/roles/3").mock(
        return_value=httpx.Response(200, json={"permissions": ["view_work_packages"]})
    )
    respx.get("http://testserver/api/v3/roles/7").mock(
        return_value=httpx.Response(200, json={"permissions": ["view_members"]})
    )
    client = OpenProjectClient(base_url="http://testserver", api_token="test-token")

    try:
        result = await permissions_service.resolve_project_access(USER, HERE, client)
    finally:
        await client.close()

    assert result == ProjectAccess(
        user_id=USER,
        project_id=HERE,
        permissions_by_project={
            HERE: frozenset({"view_work_packages"}),
            OTHER: frozenset({"view_work_packages", "view_members"}),
        },
        project_names={HERE: "Project 5", OTHER: "Project 10"},
    )
    assert memberships.calls[0].request.url.params["pageSize"] == "-1"
    assert member.call_count == 1


# -- actions (T7.1) -----------------------------------------------------------

EDITING = {
    "change_status": [{"edit_work_packages"}, {"change_work_package_status"}],
    "change_assignee": [{"edit_work_packages"}],
    "change_start_date": [{"edit_work_packages"}],
    "change_finish_date": [{"edit_work_packages"}],
    "change_progress": [{"edit_work_packages"}],
    "log_time": [{"log_time"}, {"log_own_time"}],
    "add_comment": [{"add_work_package_comments"}],
}


def editable(action: str, scope: str = "current_project") -> dict[str, Any]:
    component = spec(scope=scope)
    field = ACTIONS[action].field
    if field is None:
        component.update(block="card", card={"mode": "list"})
        component["source"]["limit"] = 5
    else:
        component["fields"].append({"field": field})
    return {**component, "spec_version": 2, "actions": [{"type": action}]}


def test_every_action_has_a_rule() -> None:
    assert set(ACTION_RULES) == set(ACTIONS) == set(EDITING)
    for rule in ACTION_RULES.values():
        assert rule.method in ("PATCH", "POST")
        assert rule.endpoint.startswith("/api/v3/")


@pytest.mark.parametrize("action", EDITING)
def test_the_gate_and_the_prompt_agree_on_each_action(action: str) -> None:
    every = set().union(*(held for held in EDITING.values() for held in held))
    enough = [{"view_work_packages"} | held for held in EDITING[action]]
    others = every - set().union(*EDITING[action])
    for held, expected in [
        *((held, True) for held in enough),
        ({"view_work_packages"} | others, False),
        (every, False),
    ]:
        user = access(here=held)
        assert passes(editable(action), user) is expected, held
        assert (action in available_actions(user)) is expected, held


def test_a_refused_action_names_its_permission_and_is_not_dropped() -> None:
    user = access(here={"view_work_packages"})

    verdict = govern(proposal(editable("add_comment")), permission_set(user), user)

    assert not verdict.approved
    assert '"Add work package comments"' in verdict.message


def test_an_action_in_another_project_does_not_count_here() -> None:
    user = access(
        here={"view_work_packages"},
        other={"view_work_packages", "edit_work_packages"},
    )

    assert available_actions(user) == ()
    assert not passes(editable("change_status"), user)
    assert "change_status" in available_actions(user, "all_projects")
    assert passes(editable("change_status", "all_projects"), user)
