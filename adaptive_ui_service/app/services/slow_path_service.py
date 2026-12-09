"""Slow path: a small agent loop for requests the fast path cannot match.

The model reads a manifest entry with `get_manifest_entry`, then proposes a new
capability with `synthesize_component`. A proposal may only change the base
capability's target and value: its action, category and required permissions are
copied from the base. The result is an ordinary `Capability`, which the caller
sends through governance like any fast-path match.

For a request that needs several changes, `compose_view` proposes a composite:
an ordered list of steps, each built from a capability the widget can apply in
the same way. Its permissions are those of every step, and it is stored as one
diff, so the gates and Undo treat it as a single change.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from loguru import logger

from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.retrieval import ScoredCapability
from adaptive_ui_service.app.prompts.slow_path import (
    COMPOSE_VIEW_TOOL,
    GET_MANIFEST_ENTRY_TOOL,
    MAX_COMPOSITE_STEPS,
    SYNTHESIZE_COMPONENT_TOOL,
    SYSTEM_PROMPT,
    TOOLS,
)
from adaptive_ui_service.app.services import llm_providers
from adaptive_ui_service.app.services.widget_placement import POSITION_PATTERN

SAFE_TARGET = re.compile(r"^[#.]?[A-Za-z][\w-]{0,63}$")
MAX_NAME_LENGTH = 120
MAX_DESCRIPTION_LENGTH = 300
CLOSEST_MATCHES = 5
COMPOSITE_ACTION = "composite"
COMPOSITE_CATEGORY = "composite"
# The changes the widget applies on screen (CHANGE_HANDLERS in
# widget/adaptive-intent-widget.js); a composite may only use these.
COMPOSABLE_ACTIONS = frozenset(
    {
        "set_column_visibility",
        "set_query",
        "select_view",
        "toggle_visibility",
        "move_widget",
    }
)


class ProposalError(ValueError):
    """A tool call the model can correct; the message is sent back to it."""


def _manifest_entry(capability: Capability) -> dict[str, Any]:
    return capability.model_dump(mode="json", exclude={"examples"})


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _synthesized_id(base: Capability, target: str) -> str:
    return f"synthesized_{base.capability_id}_{_slug(target)}"


def _checked_target(target: object) -> str:
    if not isinstance(target, str) or not SAFE_TARGET.fullmatch(target):
        raise ProposalError(
            "target must be an identifier such as 'type' or a selector such as "
            "'#some-id' (letters, digits, '_' and '-')."
        )
    return target


def _adapted_change(
    base: Capability, target: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """The base's ui_change with a new target and, where allowed, a new value."""
    ui_change: dict[str, Any] = {"action": base.ui_change["action"], "target": target}
    value = arguments.get("value")
    if "value" in base.ui_change:
        value = arguments.get("value", base.ui_change["value"])
        if type(value) is not type(base.ui_change["value"]):
            raise ProposalError(
                f"value must be a {type(base.ui_change['value']).__name__}, "
                "like the base capability's value."
            )
        ui_change["value"] = value
    elif base.ui_change["action"] == "move_widget" and value is not None:
        if not isinstance(value, str) or not POSITION_PATTERN.match(value):
            raise ProposalError(
                "A widget move's value is 'top', 'bottom', 'before:<widget>' or "
                "'after:<widget>'."
            )
        ui_change["value"] = value
    elif value is not None:
        raise ProposalError("The base capability takes no value; leave it out.")
    return ui_change


def build_proposal(
    arguments: dict[str, Any],
    manifest: dict[str, Capability],
    fetched: set[str],
) -> Capability:
    """Turn synthesize_component arguments into a capability, or raise
    ProposalError with a reason the model can act on."""
    base_id = arguments.get("base_capability_id")
    if not isinstance(base_id, str) or base_id not in manifest:
        raise ProposalError(f"Unknown base_capability_id {base_id!r}.")
    if base_id not in fetched:
        raise ProposalError(
            f"Call {GET_MANIFEST_ENTRY_TOOL} for {base_id!r} before using it."
        )
    base = manifest[base_id]
    target = _checked_target(arguments.get("target"))

    name = arguments.get("name")
    description = arguments.get("description")
    if not isinstance(name, str) or not 0 < len(name.strip()) <= MAX_NAME_LENGTH:
        raise ProposalError(f"name must be 1 to {MAX_NAME_LENGTH} characters.")
    if (
        not isinstance(description, str)
        or not 0 < len(description.strip()) <= MAX_DESCRIPTION_LENGTH
    ):
        raise ProposalError(
            f"description must be 1 to {MAX_DESCRIPTION_LENGTH} characters."
        )

    ui_change = _adapted_change(base, target, arguments)
    if ui_change == base.ui_change:
        return base

    return Capability(
        capability_id=_synthesized_id(base, target),
        name=name.strip(),
        description=description.strip(),
        category=base.category,
        required_permissions=list(base.required_permissions),
        ui_change=ui_change,
    )


def _composite_step(
    index: int,
    step: object,
    manifest: dict[str, Capability],
    fetched: set[str],
) -> tuple[str, dict[str, Any], list[str]]:
    """Return one step's name, ui_change and required permissions."""
    if not isinstance(step, dict):
        raise ProposalError(f"Step {index} must be an object.")
    base_id = step.get("base_capability_id")
    if not isinstance(base_id, str) or base_id not in manifest:
        raise ProposalError(f"Step {index}: unknown base_capability_id {base_id!r}.")
    base = manifest[base_id]
    if base.ui_change.get("action") not in COMPOSABLE_ACTIONS:
        raise ProposalError(
            f"Step {index}: {base_id!r} is not can_compose; the widget cannot "
            "apply that kind of change."
        )

    if step.get("target") is None and step.get("value") is None:
        return base.name, dict(base.ui_change), list(base.required_permissions)

    if base_id not in fetched:
        raise ProposalError(
            f"Step {index}: call {GET_MANIFEST_ENTRY_TOOL} for {base_id!r} before "
            "changing its target or value."
        )
    target = _checked_target(step.get("target", base.ui_change["target"]))
    ui_change = _adapted_change(base, target, step)
    if ui_change == base.ui_change:
        return base.name, ui_change, list(base.required_permissions)

    name = step.get("name")
    if not isinstance(name, str) or not 0 < len(name.strip()) <= MAX_NAME_LENGTH:
        raise ProposalError(
            f"Step {index}: a changed step needs a name of 1 to "
            f"{MAX_NAME_LENGTH} characters."
        )
    return name.strip(), ui_change, list(base.required_permissions)


def build_composite(
    arguments: dict[str, Any],
    manifest: dict[str, Capability],
    fetched: set[str],
) -> Capability:
    """Turn compose_view arguments into a composite capability, or raise
    ProposalError with a reason the model can act on."""
    name = arguments.get("name")
    if not isinstance(name, str) or not 0 < len(name.strip()) <= MAX_NAME_LENGTH:
        raise ProposalError(f"name must be 1 to {MAX_NAME_LENGTH} characters.")

    raw_steps = arguments.get("steps")
    if (
        not isinstance(raw_steps, list)
        or not 2 <= len(raw_steps) <= MAX_COMPOSITE_STEPS
    ):
        raise ProposalError(
            f"steps must list 2 to {MAX_COMPOSITE_STEPS} changes; for one change "
            f"call {SYNTHESIZE_COMPONENT_TOOL}."
        )

    names: list[str] = []
    steps: list[dict[str, Any]] = []
    permissions: set[str] = set()
    for index, raw_step in enumerate(raw_steps, start=1):
        step_name, ui_change, required = _composite_step(
            index, raw_step, manifest, fetched
        )
        if ui_change in steps:
            raise ProposalError(
                f"Step {index} repeats step {steps.index(ui_change) + 1}."
            )
        names.append(step_name)
        steps.append(ui_change)
        permissions.update(required)

    return Capability(
        capability_id=f"composite_{_slug(name)[:60] or 'view'}",
        name=name.strip(),
        description="; ".join(names),
        category=COMPOSITE_CATEGORY,
        required_permissions=sorted(permissions),
        ui_change={"action": COMPOSITE_ACTION, "target": "view", "steps": steps},
    )


def _first_message(payload: dict[str, Any]) -> dict[str, Any] | None:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    message = first.get("message") if isinstance(first, dict) else None
    return message if isinstance(message, dict) else None


def _parse_arguments(raw: object) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        raise ProposalError("Tool arguments must be a JSON object.")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ProposalError(f"Tool arguments are not valid JSON: {error}.") from error
    if not isinstance(parsed, dict):
        raise ProposalError("Tool arguments must be a JSON object.")
    return parsed


def _listed(capability: Capability) -> dict[str, Any]:
    entry: dict[str, Any] = {"id": capability.capability_id, "name": capability.name}
    if capability.ui_change.get("action") in COMPOSABLE_ACTIONS:
        entry["can_compose"] = True
    return entry


def _user_message(
    raw_text: str,
    capabilities: Sequence[Capability],
    candidates: Sequence[ScoredCapability],
    several_changes: bool,
) -> str:
    return json.dumps(
        {
            "request": raw_text,
            "asks_for_several_changes": several_changes,
            "capabilities": [_listed(capability) for capability in capabilities],
            "closest_matches": [
                {
                    "id": candidate.capability.capability_id,
                    "score": round(candidate.score, 3),
                }
                for candidate in candidates[:CLOSEST_MATCHES]
            ],
        },
        ensure_ascii=False,
    )


async def synthesize(
    raw_text: str,
    capabilities: Sequence[Capability],
    candidates: Sequence[ScoredCapability],
    settings: Settings,
    *,
    several_changes: bool = False,
) -> Capability | None:
    """Run the agent loop. Returns a proposal, not yet governed, or None.

    `several_changes` tells the model the request looks like more than one
    change, so a composite is likely the right answer.

    A model call fails when its tool calls are invalid or name an unknown
    capability or tool. The loop retries up to `slow_path_max_retries` failures
    and makes at most `slow_path_max_turns` model calls. A reply without a tool
    call, or no provider answering, ends it at once.
    """
    manifest = {capability.capability_id: capability for capability in capabilities}
    fetched: set[str] = set()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": _user_message(
                raw_text, capabilities, candidates, several_changes
            ),
        },
    ]
    failures = 0

    for turn in range(1, settings.slow_path_max_turns + 1):
        try:
            payload = await llm_providers.complete_chat(
                settings,
                {"messages": messages, "tools": TOOLS, "tool_choice": "auto"},
            )
        except llm_providers.LlmUnavailableError:
            logger.bind(turn=turn).warning("slow_path_llm_unavailable")
            return None

        message = _first_message(payload)
        tool_calls = message.get("tool_calls") if message else None
        if not isinstance(tool_calls, list) or not tool_calls:
            logger.bind(turn=turn).info("slow_path_gave_up")
            return None

        # Other keys are kept: Gemini 3 rejects the next turn unless each call
        # carries back its extra_content (the thought signature).
        calls = [
            {
                **call,
                "id": call.get("id") or f"call_{turn}_{index}",
                "type": "function",
                "function": call.get("function") or {},
            }
            for index, call in enumerate(tool_calls)
            if isinstance(call, dict)
        ]
        messages.append(
            {
                "role": "assistant",
                "content": message.get("content"),
                "tool_calls": calls,
            }
        )

        proposal: Capability | None = None
        failed = False
        for call in calls:
            name = call["function"].get("name")
            try:
                arguments = _parse_arguments(call["function"].get("arguments"))
                if name == GET_MANIFEST_ENTRY_TOOL:
                    capability_id = arguments.get("capability_id")
                    if capability_id not in manifest:
                        raise ProposalError(f"Unknown capability_id {capability_id!r}.")
                    fetched.add(capability_id)
                    result: dict[str, Any] = _manifest_entry(manifest[capability_id])
                elif name == SYNTHESIZE_COMPONENT_TOOL:
                    proposal = build_proposal(arguments, manifest, fetched)
                    result = {"status": "proposed"}
                elif name == COMPOSE_VIEW_TOOL:
                    proposal = build_composite(arguments, manifest, fetched)
                    result = {"status": "proposed"}
                else:
                    raise ProposalError(f"Unknown tool {name!r}.")
            except ProposalError as error:
                failed = True
                result = {"error": str(error)}
                logger.bind(turn=turn, tool=name, error=str(error)).warning(
                    "slow_path_tool_failed"
                )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

        if proposal is not None:
            logger.bind(
                turn=turn,
                failures=failures,
                capability_id=proposal.capability_id,
            ).info("slow_path_proposed")
            return proposal

        if failed:
            failures += 1
            if failures > settings.slow_path_max_retries:
                logger.bind(turn=turn, failures=failures).warning(
                    "slow_path_retries_exhausted"
                )
                return None

    logger.bind(failures=failures).warning("slow_path_turns_exhausted")
    return None
