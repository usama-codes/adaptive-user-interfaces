# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import json
from typing import Any

import pytest

from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services import llm_providers, slow_path_service


def _settings(**overrides) -> Settings:
    values = {
        "gemini_api_key": "test-key",
        "slow_path_max_retries": 3,
        "slow_path_max_turns": 6,
        **overrides,
    }
    return Settings(_env_file=None, **values)


def _turn(*calls: tuple[str, dict | str]) -> dict[str, Any]:
    """A model reply that calls the given tools."""
    return {
        "choices": [
            {
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": f"call_{index}",
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": (
                                    arguments
                                    if isinstance(arguments, str)
                                    else json.dumps(arguments)
                                ),
                            },
                        }
                        for index, (name, arguments) in enumerate(calls)
                    ],
                }
            }
        ]
    }


def _text(content: str) -> dict[str, Any]:
    return {"choices": [{"message": {"content": content}}]}


GET_ASSIGNEE = ("get_manifest_entry", {"capability_id": "column_hide_assignee"})
HIDE_TYPE = (
    "synthesize_component",
    {
        "base_capability_id": "column_hide_assignee",
        "name": "Hide the Type column",
        "description": "Hide the Type column in the work-package list.",
        "target": "type",
    },
)


class ScriptedModel:
    """Stands in for the language model: answers each call with the next reply."""

    def __init__(self, replies: list[dict[str, Any] | Exception]) -> None:
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []

    async def __call__(self, settings: Settings, body: dict[str, Any]) -> dict:
        self.requests.append(json.loads(json.dumps(body)))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch):
    def script(*replies: dict[str, Any] | Exception) -> ScriptedModel:
        scripted = ScriptedModel(list(replies))
        monkeypatch.setattr(llm_providers, "complete_chat", scripted)
        return scripted

    return script


async def _synthesize(capabilities: list[Capability], **settings) -> Capability | None:
    return await slow_path_service.synthesize(
        "hide the type column", capabilities, [], _settings(**settings)
    )


@pytest.mark.asyncio
async def test_success_reads_the_manifest_then_synthesizes(
    model, capabilities: list[Capability]
) -> None:
    scripted = model(_turn(GET_ASSIGNEE), _turn(HIDE_TYPE))

    proposal = await _synthesize(capabilities)

    base = capabilities[0]
    assert proposal == Capability(
        capability_id="synthesized_column_hide_assignee_type",
        name="Hide the Type column",
        description="Hide the Type column in the work-package list.",
        category=base.category,
        required_permissions=base.required_permissions,
        ui_change={"action": base.ui_change["action"], "target": "type"},
    )
    assert len(scripted.requests) == 2
    tool_reply = scripted.requests[1]["messages"][-1]
    assert tool_reply["role"] == "tool"
    assert tool_reply["tool_call_id"] == "call_0"
    assert json.loads(tool_reply["content"])["capability_id"] == base.capability_id
    assert "hide the type column" in scripted.requests[0]["messages"][1]["content"]


@pytest.mark.asyncio
async def test_tool_calls_are_sent_back_with_their_thought_signature(
    model, capabilities: list[Capability]
) -> None:
    signed = _turn(GET_ASSIGNEE)
    signature = {"google": {"thought_signature": "c2lnbmF0dXJl"}}
    signed["choices"][0]["message"]["tool_calls"][0]["extra_content"] = signature
    scripted = model(signed, _turn(HIDE_TYPE))

    await _synthesize(capabilities)

    echoed = scripted.requests[1]["messages"][-2]
    assert echoed["role"] == "assistant"
    assert echoed["tool_calls"][0]["extra_content"] == signature


@pytest.mark.asyncio
async def test_retry_then_success(model, capabilities: list[Capability]) -> None:
    bad_target = (
        "synthesize_component",
        {**HIDE_TYPE[1], "target": "type; display:none"},
    )
    scripted = model(_turn(GET_ASSIGNEE, bad_target), _turn(HIDE_TYPE))

    proposal = await _synthesize(capabilities)

    assert proposal is not None
    assert proposal.ui_change["target"] == "type"
    error = json.loads(scripted.requests[1]["messages"][-1]["content"])
    assert "target must be" in error["error"]


@pytest.mark.asyncio
async def test_cap_reached_returns_none(model, capabilities: list[Capability]) -> None:
    # Synthesizing before reading the base fails every time.
    scripted = model(*[_turn(HIDE_TYPE) for _ in range(10)])

    assert await _synthesize(capabilities) is None
    # The first failure plus three retries.
    assert len(scripted.requests) == 4


@pytest.mark.asyncio
async def test_turn_limit_ends_a_loop_that_only_reads(
    model, capabilities: list[Capability]
) -> None:
    scripted = model(*[_turn(GET_ASSIGNEE) for _ in range(10)])

    assert await _synthesize(capabilities, slow_path_max_turns=2) is None
    assert len(scripted.requests) == 2


@pytest.mark.asyncio
async def test_reply_without_a_tool_call_gives_up(
    model, capabilities: list[Capability]
) -> None:
    scripted = model(_text("I can't do that."))

    assert await _synthesize(capabilities) is None
    assert len(scripted.requests) == 1


@pytest.mark.asyncio
async def test_no_provider_answering_is_raised(
    model, capabilities: list[Capability]
) -> None:
    model(llm_providers.LlmUnavailableError("down"))

    with pytest.raises(llm_providers.LlmUnavailableError):
        await _synthesize(capabilities)


def _manifest(capabilities: list[Capability]) -> dict[str, Capability]:
    return {capability.capability_id: capability for capability in capabilities}


def test_proposal_keeps_the_base_action_category_and_permissions(
    capabilities: list[Capability],
) -> None:
    base = capabilities[4]
    proposal = slow_path_service.build_proposal(
        {
            "base_capability_id": base.capability_id,
            "name": "Move the news widget",
            "description": "Move the news widget to the top of the overview.",
            "target": "news",
        },
        _manifest(capabilities),
        {base.capability_id},
    )

    assert proposal.ui_change == {"action": "move_widget", "target": "news"}
    assert proposal.required_permissions == base.required_permissions
    assert proposal.category == base.category


@pytest.mark.parametrize(
    ("arguments", "fetched", "message"),
    [
        ({**HIDE_TYPE[1], "base_capability_id": "nope"}, set(), "Unknown base"),
        (HIDE_TYPE[1], set(), "before using it"),
        ({**HIDE_TYPE[1], "target": "<script>"}, None, "target must be"),
        ({**HIDE_TYPE[1], "name": ""}, None, "name must be"),
        ({**HIDE_TYPE[1], "value": "x"}, None, "takes no value"),
    ],
)
def test_invalid_proposals_explain_the_problem(
    capabilities: list[Capability],
    arguments: dict,
    fetched: set[str] | None,
    message: str,
) -> None:
    with pytest.raises(slow_path_service.ProposalError, match=message):
        slow_path_service.build_proposal(
            arguments,
            _manifest(capabilities),
            {"column_hide_assignee"} if fetched is None else fetched,
        )


def test_value_must_have_the_base_value_type(capabilities: list[Capability]) -> None:
    base = capabilities[0].model_copy(
        update={"ui_change": {**capabilities[0].ui_change, "value": False}}
    )
    manifest = {**_manifest(capabilities), base.capability_id: base}
    arguments = {**HIDE_TYPE[1], "value": "hidden"}

    with pytest.raises(slow_path_service.ProposalError, match="must be a bool"):
        slow_path_service.build_proposal(arguments, manifest, {base.capability_id})

    proposal = slow_path_service.build_proposal(
        {**HIDE_TYPE[1]}, manifest, {base.capability_id}
    )
    assert proposal.ui_change["value"] is False


@pytest.mark.asyncio
async def test_the_model_only_sees_changes_the_widget_can_apply(
    model, capabilities: list[Capability]
) -> None:
    scripted = model(_text("That is not something I can change."))

    await _synthesize(capabilities)

    offered = json.loads(scripted.requests[0]["messages"][1]["content"])
    assert {entry["id"] for entry in offered["capabilities"]} == {
        "column_hide_assignee",
        "column_show_status",
        "view_switch_to_gantt",
        "widget_move_project_summary",
    }


PANEL = Capability(
    capability_id="widget_hide_news",
    name="Hide the News widget",
    description="Hide the News widget on the project overview.",
    category="widget_visibility",
    required_permissions=["view_project"],
    ui_change={
        "action": "toggle_visibility",
        "target": "#grids-widgets-news-box",
        "value": False,
    },
)
VIEW = Capability(
    capability_id="view_switch_to_board",
    name="Show work packages as a board",
    description="Display work packages as a board.",
    category="view_toggles",
    required_permissions=["view_work_packages"],
    ui_change={"action": "select_view", "target": "work_packages", "value": "board"},
)


def _proposal(base: Capability, **arguments) -> dict:
    return {
        "base_capability_id": base.capability_id,
        "name": "A change",
        "description": "A change.",
        "target": base.ui_change["target"],
        **arguments,
    }


@pytest.mark.parametrize(
    ("base", "arguments", "message"),
    [
        # "Show the results table": the overview has no such element.
        (PANEL, {"target": "#results-table", "value": True}, "not something the page"),
        (None, {"target": "work_packages"}, "cannot apply"),
        (VIEW, {"value": "timeline"}, "value must be one of"),
        (None, {"target": "#type"}, "column id"),
        (None, {"target": "sidebar"}, "not something the page"),
    ],
    ids=[
        "invented-panel",
        "unsupported-base",
        "unknown-view",
        "selector-as-column",
        "unknown-widget",
    ],
)
def test_proposals_the_widget_cannot_apply_are_refused(
    capabilities: list[Capability],
    base: Capability | None,
    arguments: dict,
    message: str,
) -> None:
    manifest = {
        **_manifest(capabilities),
        PANEL.capability_id: PANEL,
        VIEW.capability_id: VIEW,
    }
    if base is None:
        base = {
            "cannot apply": capabilities[3],
            "column id": capabilities[0],
            "not something the page": capabilities[4],
        }[message]

    with pytest.raises(slow_path_service.ProposalError, match=message):
        slow_path_service.build_proposal(
            _proposal(base, **arguments), manifest, {base.capability_id}
        )


def test_known_panels_and_views_can_still_be_adapted(
    capabilities: list[Capability],
) -> None:
    manifest = {
        **_manifest(capabilities),
        PANEL.capability_id: PANEL,
        VIEW.capability_id: VIEW,
    }

    show_news = slow_path_service.build_proposal(
        _proposal(PANEL, value=True), manifest, {PANEL.capability_id}
    )
    calendar = slow_path_service.build_proposal(
        _proposal(VIEW, value="gantt"), manifest, {VIEW.capability_id}
    )

    assert show_news.ui_change["value"] is True
    assert calendar.ui_change["value"] == "gantt"


# Composite views (T4.4)

MY_TASKS = Capability(
    capability_id="query_filter_assigned_to_me",
    name="Show only my work packages",
    description="Filter the work-package list to work packages assigned to me.",
    category="work_package_query",
    required_permissions=["view_work_packages"],
    ui_change={
        "action": "set_query",
        "target": "work_packages",
        "value": {
            "filters": [{"field": "assigneeOrGroup", "operator": "=", "values": ["me"]}]
        },
    },
)


def _composite_manifest(capabilities: list[Capability]) -> dict[str, Capability]:
    return {
        **_manifest(capabilities),
        MY_TASKS.capability_id: MY_TASKS,
        PANEL.capability_id: PANEL,
    }


def test_a_composite_combines_steps_into_one_change(
    capabilities: list[Capability],
) -> None:
    proposal = slow_path_service.build_composite(
        {
            "name": "Focus on my work",
            "steps": [
                {"capability_id": "query_filter_assigned_to_me"},
                {"capability_id": "column_hide_assignee", "target": "author"},
                {"capability_id": "widget_move_project_summary"},
            ],
        },
        _composite_manifest(capabilities),
        {"column_hide_assignee"},
    )

    assert proposal.capability_id == "composite_focus_on_my_work"
    assert proposal.name == "Focus on my work"
    assert proposal.description == (
        "Show only my work packages; Hide the Assignee column; "
        "Move the project summary widget"
    )
    assert proposal.category == "composite"
    # Every permission any step needs.
    assert proposal.required_permissions == ["manage_dashboards", "view_work_packages"]
    assert proposal.ui_change == {
        "action": "composite",
        "target": "view",
        "value": [
            MY_TASKS.ui_change,
            {"action": "set_column_visibility", "target": "author"},
            {"action": "move_widget", "target": "project_summary"},
        ],
    }


def test_a_composite_of_one_distinct_step_is_that_step(
    capabilities: list[Capability],
) -> None:
    proposal = slow_path_service.build_composite(
        {
            "name": "Mine",
            "steps": [
                {"capability_id": "query_filter_assigned_to_me"},
                {"capability_id": "query_filter_assigned_to_me"},
            ],
        },
        _composite_manifest(capabilities),
        set(),
    )

    assert proposal == MY_TASKS


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        ([{"capability_id": "column_hide_assignee"}], "2 to 8"),
        ([{"capability_id": "column_hide_assignee"}] * 9, "2 to 8"),
        (
            [{"capability_id": "column_hide_assignee"}, {"capability_id": "nope"}],
            "Step 2: unknown",
        ),
        (
            [
                {"capability_id": "column_hide_assignee"},
                {"capability_id": "view_toggle_grouping_row"},
            ],
            "Step 2: .* cannot apply",
        ),
        (
            [
                {"capability_id": "column_hide_assignee", "target": "type"},
                {"capability_id": "column_show_status"},
            ],
            "Step 1: .*before using it",
        ),
        (
            [
                {"capability_id": "column_show_status"},
                {"capability_id": "widget_hide_news", "target": "#results-table"},
            ],
            "Step 2: .*not something the page",
        ),
    ],
    ids=[
        "one-step",
        "too-many",
        "unknown",
        "not-applicable",
        "not-read",
        "invented-target",
    ],
)
def test_invalid_composites_explain_the_problem(
    capabilities: list[Capability], steps: list[dict], message: str
) -> None:
    with pytest.raises(slow_path_service.ProposalError, match=message):
        slow_path_service.build_composite(
            {"name": "A view", "steps": steps},
            _composite_manifest(capabilities),
            {"widget_hide_news"},
        )


@pytest.mark.asyncio
async def test_the_model_can_compose_a_view(
    model, capabilities: list[Capability]
) -> None:
    scripted = model(
        _turn(
            (
                "compose_view",
                {
                    "name": "Status and Gantt",
                    "steps": [
                        {"capability_id": "column_show_status"},
                        {"capability_id": "view_switch_to_gantt"},
                    ],
                },
            )
        )
    )

    proposal = await _synthesize(capabilities)

    assert proposal is not None
    assert proposal.ui_change["action"] == "composite"
    assert len(proposal.ui_change["value"]) == 2
    assert len(scripted.requests) == 1
    tools = {tool["function"]["name"] for tool in scripted.requests[0]["tools"]}
    assert "compose_view" in tools


def test_a_move_in_a_composite_says_where_the_widget_goes(
    capabilities: list[Capability],
) -> None:
    manifest = _composite_manifest(capabilities)
    arguments = {
        "name": "Summary last",
        "steps": [
            {"capability_id": "widget_move_project_summary", "value": "bottom"},
            {"capability_id": "column_show_status"},
        ],
    }

    proposal = slow_path_service.build_composite(
        arguments, manifest, {"widget_move_project_summary"}
    )

    assert proposal.ui_change["value"][0] == {
        "action": "move_widget",
        "target": "project_summary",
        "value": "bottom",
    }
    arguments["steps"][0]["value"] = "sidebar"
    with pytest.raises(slow_path_service.ProposalError, match="top, bottom"):
        slow_path_service.build_composite(
            arguments, manifest, {"widget_move_project_summary"}
        )


@pytest.mark.parametrize("position", ["top", "after:news"])
def test_a_position_given_as_a_moves_target_becomes_its_value(
    capabilities: list[Capability], position: str
) -> None:
    manifest = _composite_manifest(capabilities)
    arguments = {
        "name": "Summary first",
        "steps": [
            {"capability_id": "widget_move_project_summary", "target": position},
            {"capability_id": "column_show_status"},
        ],
    }

    proposal = slow_path_service.build_composite(
        arguments, manifest, {"widget_move_project_summary"}
    )

    assert proposal.ui_change["value"][0] == {
        "action": "move_widget",
        "target": "project_summary",
        "value": position,
    }


def test_the_model_sees_what_each_capability_does(
    capabilities: list[Capability],
) -> None:
    message = json.loads(
        slow_path_service._user_message("newest first", capabilities[:1], [])
    )

    listed = message["capabilities"][0]
    assert listed["description"] == capabilities[0].description
    assert listed["category"] == capabilities[0].category


HIDE_TYPE_AND_STATUS = (
    "compose_view",
    {
        "name": "Type and status hidden",
        "steps": [
            {"capability_id": "column_hide_assignee", "target": "type"},
            {"capability_id": "column_hide_assignee", "target": "status"},
        ],
    },
)


async def _synthesize_several(capabilities: list[Capability]) -> Capability | None:
    return await slow_path_service.synthesize(
        "hide the type and status columns",
        capabilities,
        [],
        _settings(),
        several_changes=True,
    )


@pytest.mark.asyncio
async def test_one_change_for_several_is_held_until_the_model_composes(
    model, capabilities: list[Capability]
) -> None:
    scripted = model(_turn(GET_ASSIGNEE), _turn(HIDE_TYPE), _turn(HIDE_TYPE_AND_STATUS))

    proposal = await _synthesize_several(capabilities)

    assert proposal is not None
    assert proposal.ui_change["action"] == "composite"
    held = json.loads(scripted.requests[2]["messages"][-1]["content"])
    assert held["status"] == "held"


@pytest.mark.parametrize(
    "answer", [_turn(HIDE_TYPE), _text("It is one change.")], ids=["repeats", "stops"]
)
@pytest.mark.asyncio
async def test_a_held_change_is_kept_when_the_model_does_not_compose(
    model, capabilities: list[Capability], answer: dict[str, Any]
) -> None:
    scripted = model(_turn(GET_ASSIGNEE), _turn(HIDE_TYPE), answer)

    proposal = await _synthesize_several(capabilities)

    assert proposal is not None
    assert proposal.capability_id == "synthesized_column_hide_assignee_type"
    assert len(scripted.requests) == 3


def test_chart_values_must_be_ones_the_widget_knows() -> None:
    date_range = Capability(
        capability_id="time_chart_set_date_range",
        name="Set the work-over-time chart date range",
        description="Limit the work-over-time chart to a period.",
        category="time_charts",
        required_permissions=["view_project", "view_work_packages"],
        ui_change={
            "action": "set_date_range",
            "target": "#time-chart-panel",
            "value": "last_30_days",
        },
    )
    manifest = {date_range.capability_id: date_range}
    arguments = {
        "base_capability_id": date_range.capability_id,
        "name": "Last two weeks",
        "description": "Show the last two weeks on the chart.",
        "target": "#time-chart-panel",
        "value": "last_14_days",
    }

    proposal = slow_path_service.build_proposal(
        arguments, manifest, {date_range.capability_id}
    )
    assert proposal.ui_change["value"] == "last_14_days"

    with pytest.raises(slow_path_service.ProposalError, match="last_7_days"):
        slow_path_service.build_proposal(
            {**arguments, "value": "weekly"}, manifest, {date_range.capability_id}
        )
