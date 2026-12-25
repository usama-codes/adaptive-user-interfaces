# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Turns a table view the user keeps setting up into a component (T7.2).

The view decides what the component reads: its filters, sort, grouping and columns are
set here. The model only chooses how to show it and what to call it.
"""

from __future__ import annotations

from typing import Any

from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.services.component_generation_service import (
    GenerationOutcome,
    PermissionViolation,
    build_spec,
    generate,
)
from adaptive_ui_service.app.services.component_options import source_options
from adaptive_ui_service.app.services.data_sources import CURRENT_PROJECT
from adaptive_ui_service.app.services.implicit_signals import ViewRepeatedSignal
from adaptive_ui_service.app.services.option_catalogue import (
    OptionCatalogue,
    OptionError,
)
from adaptive_ui_service.app.services.permissions_service import ProjectAccess
from adaptive_ui_service.app.services.slow_path_service import ProposalError

PAGE = "work_packages"
SOURCE = "work_packages"
DROPPED = GenerationOutcome(
    status="failed", message="I couldn't make a component for that view."
)


async def suggest(
    view: ViewRepeatedSignal,
    *,
    catalogue: OptionCatalogue,
    access: ProjectAccess,
    settings: Settings,
) -> GenerationOutcome:
    """A component for this view, or a failed outcome when any gate refuses it.

    Raises LlmUnavailableError when no provider answers.
    """

    def adjust(arguments: dict[str, Any]) -> dict[str, Any]:
        return with_view(arguments, view)

    # The view itself must pass every gate before the model is asked anything.
    try:
        build_spec(adjust(_plain_arguments(view)), PAGE, catalogue, access)
    except (ProposalError, OptionError, PermissionViolation):
        return DROPPED

    outcome = await generate(
        request_for(view, catalogue, access),
        page=PAGE,
        current_page=PAGE,
        catalogue=catalogue,
        access=access,
        settings=settings,
        adjust=adjust,
    )
    return outcome if outcome.status == "generated" else DROPPED


def blocks_for(view: ViewRepeatedSignal) -> tuple[str, ...]:
    """The blocks that can show everything the view has."""
    if view.group_by is None:
        return ("table", "list", "card")
    return ("board",) if view.columns_added else ("board", "chart")


def with_view(arguments: dict[str, Any], view: ViewRepeatedSignal) -> dict[str, Any]:
    """The model's arguments, reading exactly what the view reads."""
    blocks = blocks_for(view)
    block = arguments.get("block")
    if block not in blocks:
        raise ProposalError(f"block must be one of: {', '.join(blocks)}.")
    arguments = {
        **arguments,
        "source": SOURCE,
        "scope": CURRENT_PROJECT,
        "filters": [item.model_dump() for item in view.filters],
        "sort": [view.sort.model_dump()] if view.sort else [],
        "actions": [],
    }
    if block == "card":
        arguments["card"] = {"mode": "list"}
    elif block == "board":
        arguments["board"] = {"column_field": view.group_by}
    elif block == "chart":
        arguments["chart"] = {
            "type": _chart_type(arguments),
            "group_by": view.group_by,
            "measure": "count",
        }
    fields = arguments.get("fields")
    if isinstance(fields, list):
        shown = {item.get("field") for item in fields if isinstance(item, dict)}
        # The model sometimes shows only the added column, without saying of what.
        missing = [{"field": "subject"}] if "subject" not in shown else []
        added = [{"field": name} for name in view.columns_added if name not in shown]
        arguments["fields"] = missing + fields + added
    return arguments


def request_for(
    view: ViewRepeatedSignal, catalogue: OptionCatalogue, access: ProjectAccess
) -> str:
    """The view in words, for the model. It names no person."""
    options = source_options(SOURCE, catalogue, access)
    parts = [
        f"filtered by {_filter_words(item.model_dump(), options)}"
        for item in view.filters
    ]
    if view.sort is not None:
        direction = "ascending" if view.sort.direction == "asc" else "descending"
        parts.append(f"sorted by {view.sort.field} {direction}")
    if view.group_by is not None:
        parts.append(f"grouped by {view.group_by}")
    if view.columns_added:
        parts.append(f"showing {', '.join(view.columns_added)}")
    return (
        "Make one component for the work packages I look up again and again: "
        f"{'; '.join(parts)}. Show it as a {' or '.join(blocks_for(view))}, with a "
        "short title that says what is in it."
    )


def _filter_words(item: dict[str, Any], options: OptionCatalogue) -> str:
    option = options.filters.get(item["field"])
    known = {
        value.id: value.name for value in (option.values if option else None) or ()
    }
    kind = (option.value_types if option else {}).get(item["operator"]) or ""
    if "User" in kind:
        known = {value: "a chosen person" for value in item["values"] if value != "me"}
    values = ", ".join(known.get(value, value) for value in item["values"])
    return f"{item['field']} {item['operator']} {values}".strip()


def _plain_arguments(view: ViewRepeatedSignal) -> dict[str, Any]:
    return {
        "title": "View",
        "page": PAGE,
        "block": blocks_for(view)[0],
        "fields": [{"field": "subject"}],
    }


def _chart_type(arguments: dict[str, Any]) -> str:
    chart = arguments.get("chart")
    kind = chart.get("type") if isinstance(chart, dict) else None
    return kind if isinstance(kind, str) else "bar"
