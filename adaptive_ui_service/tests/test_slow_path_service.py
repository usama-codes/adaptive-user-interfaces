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
async def test_no_provider_answering_gives_up(
    model, capabilities: list[Capability]
) -> None:
    model(llm_providers.LlmUnavailableError("down"))

    assert await _synthesize(capabilities) is None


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


COMPOSE_COLUMNS = (
    "compose_view",
    {
        "name": "Status instead of assignee",
        "steps": [
            {"base_capability_id": "column_hide_assignee"},
            {"base_capability_id": "column_show_status"},
        ],
    },
)


@pytest.mark.asyncio
async def test_compose_view_returns_one_composite(
    model, capabilities: list[Capability]
) -> None:
    scripted = model(_turn(COMPOSE_COLUMNS))

    proposal = await slow_path_service.synthesize(
        "hide assignee and show status",
        capabilities,
        [],
        _settings(),
        several_changes=True,
    )

    assert proposal == Capability(
        capability_id="composite_status_instead_of_assignee",
        name="Status instead of assignee",
        description="Hide the Assignee column; Show the Status column",
        category="composite",
        required_permissions=["view_work_packages"],
        ui_change={
            "action": "composite",
            "target": "view",
            "steps": [capabilities[0].ui_change, capabilities[1].ui_change],
        },
    )
    request = json.loads(scripted.requests[0]["messages"][1]["content"])
    assert request["asks_for_several_changes"] is True
    listed = {entry["id"]: entry for entry in request["capabilities"]}
    assert listed["column_hide_assignee"]["can_compose"] is True
    assert "can_compose" not in listed["view_expand_all"]
    assert "compose_view" in {
        tool["function"]["name"] for tool in scripted.requests[0]["tools"]
    }


def test_composite_needs_the_permissions_of_every_step(
    capabilities: list[Capability],
) -> None:
    composite = slow_path_service.build_composite(
        {
            "name": "Summary last, no assignee",
            "steps": [
                {"base_capability_id": "column_hide_assignee"},
                {
                    "base_capability_id": "widget_move_project_summary",
                    "value": "bottom",
                    "name": "Move the summary to the bottom",
                },
            ],
        },
        _manifest(capabilities),
        {"widget_move_project_summary"},
    )

    assert composite.required_permissions == ["manage_dashboards", "view_work_packages"]
    assert composite.ui_change["steps"][1] == {
        "action": "move_widget",
        "target": "project_summary",
        "value": "bottom",
    }
    assert composite.description == (
        "Hide the Assignee column; Move the summary to the bottom"
    )


HIDE_ASSIGNEE_STEP = {"base_capability_id": "column_hide_assignee"}
SHOW_STATUS_STEP = {"base_capability_id": "column_show_status"}


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"name": "", "steps": [HIDE_ASSIGNEE_STEP, SHOW_STATUS_STEP]}, "name must be"),
        ({"name": "One", "steps": [HIDE_ASSIGNEE_STEP]}, "2 to 8"),
        ({"name": "Many", "steps": [HIDE_ASSIGNEE_STEP] * 9}, "2 to 8"),
        (
            {"name": "Twice", "steps": [HIDE_ASSIGNEE_STEP, HIDE_ASSIGNEE_STEP]},
            "Step 2 repeats step 1",
        ),
        (
            {
                "name": "Unknown",
                "steps": [HIDE_ASSIGNEE_STEP, {"base_capability_id": "x"}],
            },
            "Step 2: unknown base",
        ),
        (
            {
                "name": "Chart",
                "steps": [
                    HIDE_ASSIGNEE_STEP,
                    {"base_capability_id": "time_chart_group_by_month"},
                ],
            },
            "not can_compose",
        ),
        (
            {
                "name": "Unread",
                "steps": [
                    {"base_capability_id": "column_show_status", "target": "type"},
                    HIDE_ASSIGNEE_STEP,
                ],
            },
            "Step 1: call get_manifest_entry",
        ),
        (
            {
                "name": "Unnamed",
                "steps": [
                    {"base_capability_id": "column_hide_assignee", "target": "type"},
                    SHOW_STATUS_STEP,
                ],
            },
            "Step 1: a changed step needs a name",
        ),
        (
            {
                "name": "Sidebar",
                "steps": [
                    HIDE_ASSIGNEE_STEP,
                    {
                        "base_capability_id": "widget_move_project_summary",
                        "value": "sidebar",
                        "name": "Summary to the sidebar",
                    },
                ],
            },
            "top', 'bottom'",
        ),
    ],
)
def test_invalid_composites_explain_the_problem(
    capabilities: list[Capability], arguments: dict, message: str
) -> None:
    with pytest.raises(slow_path_service.ProposalError, match=message):
        slow_path_service.build_composite(
            arguments,
            _manifest(capabilities),
            {"column_hide_assignee", "widget_move_project_summary"},
        )
