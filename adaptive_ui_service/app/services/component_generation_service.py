# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Generates component specs for requests no existing UI can answer (T6.2).

The model fills in a spec from the pages, blocks and data this user may read. Each
spec passes the schema, the option gate and the permission gate here, and governance
again in the router, before anyone sees it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from loguru import logger

from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.component_spec import (
    ACTIONS,
    EDITABLE_VERSION,
    MAX_CARD_ROWS,
    MAX_ROWS,
    PAGE_NAMES,
    PAGE_SLOTS,
    PERSONAL_PAGES,
    READ_ONLY_VERSION,
    SOURCES,
)
from adaptive_ui_service.app.prompts.component_generation import (
    CANNOT_BUILD_REASONS,
    CANNOT_BUILD_TOOL,
    GENERATE_COMPONENT_TOOL,
    NO_DATA,
    NOT_A_COMPONENT,
    NOT_PERMITTED,
    SYSTEM_PROMPT,
    TOOLS,
)
from adaptive_ui_service.app.services import llm_providers
from adaptive_ui_service.app.services.component_options import (
    resolve_spec,
    source_options,
)
from adaptive_ui_service.app.services.data_sources import (
    ALL_PROJECTS,
    CURRENT_PROJECT,
    available_actions,
    available_sources,
    missing_for,
    spec_violation,
)
from adaptive_ui_service.app.services.governance_service import (
    permission_rejected_message,
    validate_component_spec,
    violation_message,
)
from adaptive_ui_service.app.services.option_catalogue import (
    OptionCatalogue,
    OptionError,
)
from adaptive_ui_service.app.services.permissions_service import ProjectAccess
from adaptive_ui_service.app.services.slow_path_service import (
    ProposalError,
    first_message,
    parse_arguments,
    slug,
)

COMPONENT_CATEGORY = "component"
MAX_ERROR_LENGTH = 400
BLOCK_SETTINGS = ("chart", "card", "board")

NO_DATA_MESSAGE = (
    "I can't make that component: OpenProject has no data for it that I can show. I "
    "can build tables, lists, cards, charts and boards from work packages, time "
    "entries, meetings, versions, project members, news and your profile."
)
# Said once: the model sometimes misses a source that has the data.
CHECK_SOURCES = (
    f"Look through `sources` once more. If one has what the request names, call "
    f"{GENERATE_COMPONENT_TOOL} with it; if none does, call {CANNOT_BUILD_TOOL} again."
)
GENERATION_FAILED_MESSAGE = (
    "I couldn't make that component. Try naming what it should show, for example "
    '"a list of my overdue work packages".'
)


@dataclass(frozen=True)
class GenerationOutcome:
    """A spec that passed every check, or why there is none.

    ``not_a_component`` means the request is about existing UI or project data, so the
    caller may still try its other paths.
    """

    status: Literal["generated", "rejected", "failed", "not_a_component"]
    capability: Capability | None = None
    message: str = ""


class PermissionViolation(Exception):
    """The user may not read what the request needs. The message is for the user."""


def component_capability(spec: dict[str, Any]) -> Capability:
    """The change that adds this component; ``spec_violation`` checks who may."""
    return Capability(
        capability_id=f"component_{spec['id']}",
        name=spec["title"],
        description=f"A {spec['block']} for {PAGE_NAMES[spec['page']]}.",
        category=COMPONENT_CATEGORY,
        required_permissions=[],
        ui_change={"action": "add_component", "target": spec["id"], "value": spec},
    )


def default_scope(page: str | None, access: ProjectAccess) -> str:
    if page in PERSONAL_PAGES or access.project_id is None:
        return ALL_PROJECTS
    return CURRENT_PROJECT


def build_spec(
    arguments: dict[str, Any],
    page: str | None,
    catalogue: OptionCatalogue,
    access: ProjectAccess,
) -> dict[str, Any]:
    """The checked spec for generate_component arguments.

    Raises ProposalError for the model to correct, OptionError for something this
    instance does not have, and PermissionViolation for what the user may not read.
    """
    spec = _assemble(arguments, page)
    _check_schema(spec)
    violation = spec_violation(_with_project_ids(spec, catalogue, access), access)
    if violation:
        raise PermissionViolation(violation_message(violation))
    spec = resolve_spec(spec, catalogue, access)
    _check_schema(spec)
    return spec


def _assemble(arguments: dict[str, Any], page: str | None) -> dict[str, Any]:
    arguments = _without_nulls(arguments)
    if arguments.get("source") not in SOURCES:
        raise ProposalError(f"source must be one of: {', '.join(SOURCES)}.")
    title = arguments.get("title")
    block = arguments.get("block")
    actions = _action_names(arguments)
    spec = {
        "spec_version": EDITABLE_VERSION if actions else READ_ONLY_VERSION,
        "id": _component_id(title if isinstance(title, str) else ""),
        "actions": [{"type": name} for name in actions],
        **{
            key: arguments[key]
            for key in ("page", "slot", "title", "block", "fields")
            if key in arguments
        },
        "source": {
            "name": arguments["source"],
            **{
                key: arguments[key]
                for key in ("scope", "filters", "sort", "limit")
                if key in arguments
            },
        },
    }
    if page is not None:
        spec["page"] = page
    slots = PAGE_SLOTS.get(spec.get("page", ""), ())
    if slots and spec.get("slot") not in slots:
        spec["slot"] = slots[0]
    if block in BLOCK_SETTINGS:
        if not isinstance(arguments.get(block), dict):
            raise ProposalError(f"A {block} needs its {block} settings.")
        spec[block] = arguments[block]
    _show_edited_fields(spec, actions)
    _complete_source(spec)
    return spec


def _action_names(arguments: dict[str, Any]) -> list[str]:
    names = arguments.get("actions") or []
    if not isinstance(names, list) or any(name not in list(ACTIONS) for name in names):
        raise ProposalError(f"actions must be from: {', '.join(ACTIONS)}.")
    return list(dict.fromkeys(names))


def _show_edited_fields(spec: dict[str, Any], actions: list[str]) -> None:
    """Add the columns that the edits happen in."""
    fields = spec.get("fields")
    if not isinstance(fields, list):
        return
    shown = {item.get("field") for item in fields if isinstance(item, dict)}
    spec["fields"] = fields + [
        {"field": ACTIONS[name].field}
        for name in actions
        if ACTIONS[name].controls.get(spec.get("block", "")) == "cell"
        and ACTIONS[name].field not in shown
    ]


def _complete_source(spec: dict[str, Any]) -> None:
    source = spec["source"]
    block = spec.get("block")
    # These are worked out from the rows read, so a short page gives wrong totals.
    if block in ("chart", "board") or spec.get("card", {}).get("mode") == "sum":
        source["limit"] = MAX_ROWS
    elif block == "card" and isinstance(source.get("limit"), int):
        source["limit"] = min(source["limit"], MAX_CARD_ROWS)
    # Without any filter, OpenProject returns only open work packages.
    if source["name"] == "work_packages" and not source.get("filters"):
        source["filters"] = [{"field": "status", "operator": "*", "values": []}]


def _component_id(title: str) -> str:
    name = slug(title).replace("_", "-")[:48].strip("-")
    return name if name[:1].isalpha() else f"c-{name}"[:48].strip("-")


def _without_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_nulls(item) for item in value]
    return value


def _check_schema(spec: dict[str, Any]) -> None:
    result = validate_component_spec(spec)
    if not result.passed:
        raise ProposalError(result.reason[:MAX_ERROR_LENGTH])


def _with_project_ids(
    spec: dict[str, Any], catalogue: OptionCatalogue, access: ProjectAccess
) -> dict[str, Any]:
    """The spec with the user's own projects named by id; other names stay, so the
    permission gate refuses them without saying whether they exist."""
    options = source_options(spec["source"]["name"], catalogue, access)

    def resolved(item: dict[str, Any]) -> dict[str, Any]:
        if item["field"] not in ("project", "subprojectId"):
            return item
        try:
            return options.resolve_filter(item)
        except OptionError:
            return item

    source = spec["source"]
    if "filters" not in source:
        return spec
    return {
        **spec,
        "source": {**source, "filters": [resolved(i) for i in source["filters"]]},
    }


def _refusal(
    arguments: dict[str, Any], page: str | None, access: ProjectAccess
) -> GenerationOutcome:
    reason = arguments.get("reason")
    if reason not in CANNOT_BUILD_REASONS:
        raise ProposalError(f"reason must be one of: {', '.join(CANNOT_BUILD_REASONS)}")
    if reason == NOT_A_COMPONENT:
        return GenerationOutcome(status="not_a_component")
    if reason != NOT_PERMITTED:
        return GenerationOutcome(status="failed", message=NO_DATA_MESSAGE)

    source = arguments.get("source")
    fields = arguments.get("fields") or []
    actions = _action_names(arguments)
    if source not in SOURCES or not isinstance(fields, list):
        raise ProposalError(
            "not_permitted needs the source, and the fields and actions if any."
        )
    missing = missing_for(source, fields, access, default_scope(page, access), actions)
    if not missing:
        raise ProposalError(
            f"The user may read {source} and use those fields and actions; call "
            f"{GENERATE_COMPONENT_TOOL} instead."
        )
    return GenerationOutcome(
        status="rejected", message=permission_rejected_message(missing)
    )


def _sources_for_prompt(
    available: dict[str, dict[str, Any]],
    catalogue: OptionCatalogue,
    access: ProjectAccess,
) -> dict[str, Any]:
    described = {}
    for name, names in available.items():
        definition = SOURCES[name]
        options = source_options(name, catalogue, access)
        summary = options.prompt_summary()
        entry: dict[str, Any] = {
            "fields": names["fields"],
            "blocks": names["blocks"],
            "group_by": [n for n in definition.groupable if n in names["fields"]],
            "sum": [n for n in definition.summable if n in names["fields"]],
            "filters": {
                filter_name: option
                for filter_name, option in summary["filters"].items()
                if filter_name in names["filters"] or names["custom_fields"]
            },
            "sort": names["sorts"],
        }
        for filter_name in names["own_user_filters"]:
            if filter_name in entry["filters"]:
                entry["filters"][filter_name]["values"] = "only 'me'"
        if options.columns:
            entry["custom_fields"] = options.columns
        described[name] = entry
    return described


def _actions_for_prompt(names: Iterable[str]) -> dict[str, Any]:
    return {
        name: {"blocks": list(ACTIONS[name].controls), "field": ACTIONS[name].field}
        for name in names
    }


def _not_permitted(
    available: dict[str, dict[str, Any]], actions: Iterable[str]
) -> dict[str, Any]:
    fields = {
        name: missing
        for name, names in available.items()
        if (missing := [f for f in SOURCES[name].fields if f not in names["fields"]])
    }
    return {
        "sources": [name for name in SOURCES if name not in available],
        "fields": fields,
        "actions": [name for name in ACTIONS if name not in actions],
    }


def _user_message(
    raw_text: str,
    page: str | None,
    current_page: str | None,
    catalogue: OptionCatalogue,
    access: ProjectAccess,
    today: date,
    current_spec: dict[str, Any] | None = None,
    requested_actions: Iterable[str] = (),
) -> str:
    scope = default_scope(page or current_page, access)
    available = available_sources(access, scope)
    actions = available_actions(access, scope)
    pages: Iterable[str] = PAGE_SLOTS if page is None else (page,)
    return json.dumps(
        {
            "request": raw_text,
            "today": f"{today.isoformat()} ({today:%A})",
            "page": page,
            "current_page": current_page,
            "current_spec": current_spec,
            **(
                {"requested_actions": list(requested_actions)}
                if requested_actions
                else {}
            ),
            "slots": {name: PAGE_SLOTS[name] for name in pages},
            "default_scope": scope,
            "sources": _sources_for_prompt(available, catalogue, access),
            "actions": _actions_for_prompt(actions),
            "not_permitted": _not_permitted(available, actions),
        },
        ensure_ascii=False,
    )


async def generate(
    raw_text: str,
    *,
    page: str | None,
    current_page: str | None,
    catalogue: OptionCatalogue,
    access: ProjectAccess,
    settings: Settings,
    today: date | None = None,
    current_spec: dict[str, Any] | None = None,
    requested_actions: Iterable[str] = (),
    adjust: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> GenerationOutcome:
    """Ask the model for a component spec and check it.

    ``page`` is where the component must go; without it the model chooses. An invalid
    spec is sent back to the model with the reason, up to `slow_path_max_retries`
    times. A permission violation ends at once: another try could only leave out what
    the user asked for. ``current_spec`` is a proposal the user is changing (T6.9), and
    ``requested_actions`` are the edits normalization found in the request (T7.6).
    ``adjust`` sets the arguments that are not the model's to choose (T7.2); it may
    raise ProposalError.
    Raises LlmUnavailableError when no provider answers.
    """
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": _user_message(
                raw_text,
                page,
                current_page,
                catalogue,
                access,
                today or date.today(),
                current_spec,
                requested_actions,
            ),
        },
    ]
    reply = GENERATION_FAILED_MESSAGE

    for attempt in range(settings.slow_path_max_retries + 1):
        payload = await llm_providers.complete_chat(
            settings, {"messages": messages, "tools": TOOLS, "tool_choice": "auto"}
        )
        message = first_message(payload) or {}
        calls = [c for c in message.get("tool_calls") or [] if isinstance(c, dict)]
        if not calls:
            logger.bind(attempt=attempt).info("component_generation_gave_up")
            return GenerationOutcome(status="failed", message=reply)

        # Other keys are kept: Gemini 3 needs each call's thought signature back.
        call = {
            **calls[0],
            "id": calls[0].get("id") or f"call_{attempt}",
            "type": "function",
            "function": calls[0].get("function") or {},
        }
        name = call["function"].get("name")
        try:
            arguments = parse_arguments(call["function"].get("arguments"))
            if name == CANNOT_BUILD_TOOL:
                if arguments.get("reason") == NO_DATA and attempt == 0:
                    raise ProposalError(CHECK_SOURCES)
                outcome = _refusal(arguments, page or current_page, access)
                logger.bind(attempt=attempt, status=outcome.status).info(
                    "component_generation_refused"
                )
                return outcome
            if name != GENERATE_COMPONENT_TOOL:
                raise ProposalError(f"Unknown tool {name!r}.")
            if adjust is not None:
                arguments = adjust(arguments)
            spec = build_spec(arguments, page, catalogue, access)
        except PermissionViolation as violation:
            logger.bind(attempt=attempt).warning("component_generation_not_permitted")
            return GenerationOutcome(status="rejected", message=str(violation))
        except (ProposalError, OptionError) as error:
            if isinstance(error, OptionError):
                reply = str(error)
            logger.bind(attempt=attempt, tool=name, error=str(error)).warning(
                "component_generation_failed"
            )
            messages += [
                {
                    "role": "assistant",
                    "content": message.get("content"),
                    "tool_calls": [call],
                },
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps({"error": str(error)}, ensure_ascii=False),
                },
            ]
            continue

        logger.bind(attempt=attempt, block=spec["block"], page=spec["page"]).info(
            "component_generated"
        )
        return GenerationOutcome(
            status="generated", capability=component_capability(spec)
        )

    logger.warning("component_generation_retries_exhausted")
    return GenerationOutcome(status="failed", message=reply)
