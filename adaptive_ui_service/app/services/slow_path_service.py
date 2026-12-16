# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Slow path: a small agent loop for requests the fast path cannot match.

For a request that needs several changes, the model calls `compose_view`
instead: a composite of 2 to 8 manifest capabilities, each optionally adapted
the same way, stored as one version so one Undo reverts it (T4.4).

The model reads a manifest entry with `get_manifest_entry`, then proposes a new
capability with `synthesize_component`. A proposal may only change the base
capability's target and value: its action, category and required permissions are
copied from the base. The result is an ordinary `Capability`, which the caller
sends through governance like any fast-path match.

The model only sees capabilities the widget can apply, and a target must be
something the widget can find: any column id, but only the panels, widgets and
views the manifest or the overview already has. A proposal for anything else
is refused, so the model cannot invent an element such as a "results table".
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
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
from adaptive_ui_service.app.services.change_scope import (
    COLUMN_ID,
    known_targets,
    required_permissions,
)
from adaptive_ui_service.app.services.chart_values import (
    DATE_PRESETS,
    DATE_RANGE_ACTION,
    GROUPING_ACTION,
    GROUPINGS,
)
from adaptive_ui_service.app.services.governance_service import COMPOSITE_ACTION
from adaptive_ui_service.app.services.option_catalogue import (
    OptionCatalogue,
    OptionError,
)
from adaptive_ui_service.app.services.widget_placement import POSITION_PATTERN
from adaptive_ui_service.app.services.widget_support import WIDGET_VIEWS, applies

SAFE_TARGET = re.compile(r"^[#.]?[A-Za-z][\w-]{0,63}$")
MAX_NAME_LENGTH = 120
MAX_DESCRIPTION_LENGTH = 300
CLOSEST_MATCHES = 5


class ProposalError(ValueError):
    """A tool call the model can correct; the message is sent back to it."""


def _manifest_entry(capability: Capability) -> dict[str, Any]:
    return capability.model_dump(mode="json", exclude={"examples"})


def _check_target(
    base: Capability, target: str, manifest: dict[str, Capability]
) -> None:
    known = known_targets(base.ui_change["action"], manifest.values())
    if known is None:
        if not COLUMN_ID.fullmatch(target):
            raise ProposalError("A column target is a column id such as 'type'.")
        return
    if target not in known:
        raise ProposalError(
            f"{target!r} is not something the page has. Use one of: "
            f"{', '.join(sorted(str(name) for name in known))}; if none fits, "
            "call no tool."
        )


_ALLOWED_VALUES = {
    "select_view": tuple(sorted(WIDGET_VIEWS)),
    GROUPING_ACTION: GROUPINGS,
    DATE_RANGE_ACTION: DATE_PRESETS,
}


def _check_value(base: Capability, value: Any) -> None:
    allowed = _ALLOWED_VALUES.get(base.ui_change["action"])
    if allowed is not None and value not in allowed:
        raise ProposalError(f"value must be one of: {', '.join(allowed)}.")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:60]


def _synthesized_id(base: Capability, target: str) -> str:
    return f"synthesized_{base.capability_id}_{_slug(target)}"


def _resolve_options(
    ui_change: dict[str, Any], catalogue: OptionCatalogue | None
) -> dict[str, Any]:
    if catalogue is None:
        return ui_change
    try:
        return catalogue.resolve_change(ui_change)
    except OptionError as error:
        logger.bind(reason=str(error)).warning("option_rejected")
        raise OptionProposalError(str(error)) from error


class OptionProposalError(ProposalError):
    """The change names a filter, value, sort, grouping or column the table
    does not have. Its message is written for the user."""


def build_proposal(
    arguments: dict[str, Any],
    manifest: dict[str, Capability],
    fetched: set[str],
    catalogue: OptionCatalogue | None = None,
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
    if not applies(base):
        raise ProposalError(f"{base_id!r} is a change the page cannot apply.")

    target = arguments.get("target")
    if (
        base.ui_change["action"] == "move_widget"
        and isinstance(target, str)
        and POSITION_PATTERN.match(target)
        and not arguments.get("value")
    ):
        # Models often put "top" in target; the base already names the widget.
        arguments = {**arguments, "target": base.ui_change["target"], "value": target}
        target = arguments["target"]
    if not isinstance(target, str) or not SAFE_TARGET.fullmatch(target):
        raise ProposalError(
            "target must be an identifier such as 'type' or a selector such as "
            "'#some-id' (letters, digits, '_' and '-')."
        )
    _check_target(base, target, manifest)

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

    ui_change: dict[str, Any] = {"action": base.ui_change["action"], "target": target}
    if "value" in base.ui_change:
        value = arguments.get("value", base.ui_change["value"])
        if type(value) is not type(base.ui_change["value"]):
            raise ProposalError(
                f"value must be a {type(base.ui_change['value']).__name__}, "
                "like the base capability's value."
            )
        _check_value(base, value)
        ui_change["value"] = value
    elif base.ui_change["action"] == "move_widget" and arguments.get("value"):
        # A move in a composite says where the widget goes; a single move gets
        # its position from the request text (widget_placement).
        position = arguments["value"]
        if not isinstance(position, str) or not POSITION_PATTERN.match(position):
            raise ProposalError(
                "A move's value is top, bottom, before:<widget> or after:<widget>."
            )
        ui_change["value"] = position
    elif arguments.get("value") is not None:
        raise ProposalError("The base capability takes no value; leave it out.")

    ui_change = _resolve_options(ui_change, catalogue)
    if ui_change == _resolve_options(base.ui_change, catalogue):
        return base

    return Capability(
        capability_id=_synthesized_id(base, target),
        name=name.strip(),
        description=description.strip(),
        category=base.category,
        required_permissions=sorted(
            set(base.required_permissions)
            | required_permissions(ui_change, manifest.values())
        ),
        ui_change=ui_change,
    )


def build_composite(
    arguments: dict[str, Any],
    manifest: dict[str, Capability],
    fetched: set[str],
    catalogue: OptionCatalogue | None = None,
) -> Capability:
    """Turn compose_view arguments into one capability whose change is the list
    of steps, or raise ProposalError. It needs every permission a step needs."""
    name = arguments.get("name")
    if not isinstance(name, str) or not 0 < len(name.strip()) <= MAX_NAME_LENGTH:
        raise ProposalError(f"name must be 1 to {MAX_NAME_LENGTH} characters.")

    raw_steps = arguments.get("steps")
    if not isinstance(raw_steps, list) or not 2 <= len(raw_steps) <= (
        MAX_COMPOSITE_STEPS
    ):
        raise ProposalError(
            f"steps must be a list of 2 to {MAX_COMPOSITE_STEPS} changes."
        )

    steps: list[Capability] = []
    for index, step in enumerate(raw_steps, start=1):
        if not isinstance(step, dict):
            raise ProposalError(f"Step {index} must be an object.")
        capability_id = step.get("capability_id")
        if capability_id not in manifest:
            raise ProposalError(
                f"Step {index}: unknown capability_id {capability_id!r}."
            )
        base = manifest[capability_id]
        if "target" in step or step.get("value") is not None:
            try:
                capability = build_proposal(
                    {
                        "base_capability_id": capability_id,
                        "name": base.name,
                        "description": base.description,
                        "target": step.get("target", base.ui_change["target"]),
                        "value": step.get("value"),
                    },
                    manifest,
                    fetched,
                    catalogue,
                )
            except OptionProposalError:
                raise
            except ProposalError as error:
                raise ProposalError(f"Step {index}: {error}") from error
        elif not applies(base):
            raise ProposalError(
                f"Step {index}: {capability_id!r} is a change the page cannot apply."
            )
        else:
            capability = base
        if capability.ui_change not in (step.ui_change for step in steps):
            steps.append(capability)

    if len(steps) == 1:
        return steps[0]

    return Capability(
        capability_id=f"composite_{_slug(name)}",
        name=name.strip(),
        description="; ".join(step.name for step in steps),
        category="composite",
        required_permissions=sorted(
            {permission for step in steps for permission in step.required_permissions}
        ),
        ui_change={
            "action": COMPOSITE_ACTION,
            "target": "view",
            "value": [step.ui_change for step in steps],
        },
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


SEVERAL_CHANGES_CHECK = (
    "Not applied yet: the request seems to name several changes. If it does, "
    "call compose_view with all of them; if it really is one change, call "
    "synthesize_component again."
)


def _user_message(
    raw_text: str,
    capabilities: Sequence[Capability],
    candidates: Sequence[ScoredCapability],
    several_changes: bool = False,
    catalogue: OptionCatalogue | None = None,
) -> str:
    hint = (
        {
            "hint": (
                "The request seems to ask for several changes; if the listed "
                "capabilities can make them, call compose_view with their ids."
            )
        }
        if several_changes
        else {}
    )
    return json.dumps(
        {
            "request": raw_text,
            **hint,
            "capabilities": [
                {
                    "id": capability.capability_id,
                    "name": capability.name,
                    "description": capability.description,
                    "category": capability.category,
                }
                for capability in capabilities
            ],
            "closest_matches": [
                {
                    "id": candidate.capability.capability_id,
                    "score": round(candidate.score, 3),
                }
                for candidate in candidates[:CLOSEST_MATCHES]
            ],
            **(
                {"query_options": catalogue.prompt_summary()}
                if catalogue is not None
                else {}
            ),
        },
        ensure_ascii=False,
    )


@dataclass(frozen=True)
class SlowPathOutcome:
    """A proposal, not yet governed, or None. `refused` is True when the model
    proposed a change and a check refused it, for example a made-up panel."""

    proposal: Capability | None
    refused: bool = False
    # Why the last proposal was refused, when it named an option the table
    # lacks: a better reply than the closest capability.
    option_error: str | None = None


async def synthesize(
    raw_text: str,
    capabilities: Sequence[Capability],
    candidates: Sequence[ScoredCapability],
    settings: Settings,
    several_changes: bool = False,
    catalogue: OptionCatalogue | None = None,
) -> Capability | None:
    outcome = await run(
        raw_text, capabilities, candidates, settings, several_changes, catalogue
    )
    return outcome.proposal


async def run(
    raw_text: str,
    capabilities: Sequence[Capability],
    candidates: Sequence[ScoredCapability],
    settings: Settings,
    several_changes: bool = False,
    catalogue: OptionCatalogue | None = None,
) -> SlowPathOutcome:
    """Run the agent loop.

    A model call fails when its tool calls are invalid or name an unknown
    capability or tool. The loop retries up to `slow_path_max_retries` failures
    and makes at most `slow_path_max_turns` model calls. A reply without a tool
    call ends it at once. When no provider answers, a held proposal is returned,
    or else LlmUnavailableError is raised.
    """
    capabilities = [capability for capability in capabilities if applies(capability)]
    candidates = [
        candidate for candidate in candidates if applies(candidate.capability)
    ]
    manifest = {capability.capability_id: capability for capability in capabilities}
    fetched: set[str] = set()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": _user_message(
                raw_text, capabilities, candidates, several_changes, catalogue
            ),
        },
    ]
    failures = 0
    held: Capability | None = None
    refused = False
    option_error: str | None = None

    def outcome(proposal: Capability | None) -> SlowPathOutcome:
        return SlowPathOutcome(
            proposal=proposal,
            refused=refused,
            option_error=None if proposal is not None else option_error,
        )

    for turn in range(1, settings.slow_path_max_turns + 1):
        try:
            payload = await llm_providers.complete_chat(
                settings,
                {"messages": messages, "tools": TOOLS, "tool_choice": "auto"},
            )
        except llm_providers.LlmUnavailableError:
            logger.bind(turn=turn).warning("slow_path_llm_unavailable")
            if held is not None:
                return outcome(held)
            raise

        message = _first_message(payload)
        tool_calls = message.get("tool_calls") if message else None
        if not isinstance(tool_calls, list) or not tool_calls:
            reply = (message or {}).get("content")
            logger.bind(
                turn=turn, reply=reply[:200] if isinstance(reply, str) else None
            ).info("slow_path_gave_up")
            return outcome(held)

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
                    single = build_proposal(arguments, manifest, fetched, catalogue)
                    if several_changes and held is None:
                        held = single
                        result = {"status": "held", "note": SEVERAL_CHANGES_CHECK}
                    else:
                        proposal = single
                        result = {"status": "proposed"}
                elif name == COMPOSE_VIEW_TOOL:
                    proposal = build_composite(arguments, manifest, fetched, catalogue)
                    result = {"status": "proposed"}
                else:
                    raise ProposalError(f"Unknown tool {name!r}.")
            except ProposalError as error:
                failed = True
                if name in (SYNTHESIZE_COMPONENT_TOOL, COMPOSE_VIEW_TOOL):
                    refused = True
                    option_error = (
                        str(error) if isinstance(error, OptionProposalError) else None
                    )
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
            return outcome(proposal)

        if failed:
            failures += 1
            if failures > settings.slow_path_max_retries:
                logger.bind(turn=turn, failures=failures).warning(
                    "slow_path_retries_exhausted"
                )
                return outcome(held)

    logger.bind(failures=failures).warning("slow_path_turns_exhausted")
    return outcome(held)
