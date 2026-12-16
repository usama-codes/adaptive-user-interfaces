# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Implicit intent signals (T4.7 spike, T5.2).

The widget counts how the user works with the page and offers a change; this
turns the signal behind an accepted suggestion into a manifest capability. The
signal never carries a change of its own, so only manifest changes can result.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services.option_catalogue import (
    QUERY_OPERATORS,
    QUERY_VALUE_PATTERN,
)
from adaptive_ui_service.app.services.router import intent_for_capability

# OpenProject column ids whose manifest target differs (COLUMN_IDS in the widget).
_MANIFEST_COLUMNS = {"assignee": "assignedTo"}

FieldName = Annotated[str, Field(pattern=r"^[A-Za-z][\w-]*$", max_length=64)]
FilterOperator = Literal[QUERY_OPERATORS]  # type: ignore[valid-type]
FilterValue = Annotated[str, Field(pattern=QUERY_VALUE_PATTERN)]


class _Signal(BaseModel):
    """Something the user did by hand in `occurrences` of their last `visits`
    visits."""

    model_config = ConfigDict(extra="forbid")

    occurrences: int = Field(ge=1, le=1000)
    visits: int = Field(ge=1, le=1000)

    @model_validator(mode="after")
    def occurrences_within_visits(self) -> _Signal:
        if self.occurrences > self.visits:
            # Not ValueError: the 422 handler cannot serialize an exception in ctx.
            raise PydanticCustomError(
                "occurrences_exceed_visits", "occurrences cannot exceed visits"
            )
        return self

    @property
    def confidence(self) -> float:
        return self.occurrences / self.visits

    def matches(self, ui_change: dict) -> bool:
        raise NotImplementedError


class _ColumnSignal(_Signal):
    column: FieldName

    def _matches_visibility(self, ui_change: dict, visible: bool) -> bool:
        return (
            ui_change.get("action") == "set_column_visibility"
            and ui_change.get("target")
            == _MANIFEST_COLUMNS.get(self.column, self.column)
            and ui_change.get("value") is visible
        )


class ColumnHiddenSignal(_ColumnSignal):
    """A column of the saved query removed from the table by hand."""

    type: Literal["column_hidden"]

    def matches(self, ui_change: dict) -> bool:
        return self._matches_visibility(ui_change, False)


class ColumnShownSignal(_ColumnSignal):
    """A column the saved query lacks, added to the table by hand."""

    type: Literal["column_shown"]

    def matches(self, ui_change: dict) -> bool:
        return self._matches_visibility(ui_change, True)


def _sets_work_package_query(ui_change: dict, value: dict) -> bool:
    return (
        ui_change.get("action") == "set_query"
        and ui_change.get("target") == "work_packages"
        and ui_change.get("value") == value
    )


class FilterAppliedSignal(_Signal):
    """A filter the saved query lacks, applied by hand."""

    type: Literal["filter_applied"]
    field: FieldName
    operator: FilterOperator
    values: list[FilterValue] = Field(max_length=5)

    def matches(self, ui_change: dict) -> bool:
        return _sets_work_package_query(
            ui_change,
            {
                "filters": [
                    {
                        "field": self.field,
                        "operator": self.operator,
                        "values": self.values,
                    }
                ]
            },
        )


class SortAppliedSignal(_Signal):
    """A sort order other than the saved query's, chosen by hand."""

    type: Literal["sort_applied"]
    field: FieldName
    direction: Literal["asc", "desc"]

    def matches(self, ui_change: dict) -> bool:
        return _sets_work_package_query(
            ui_change, {"sort_by": {"field": self.field, "direction": self.direction}}
        )


class GroupAppliedSignal(_Signal):
    """A grouping other than the saved query's, chosen by hand; `null` when the
    user removed the grouping."""

    type: Literal["group_applied"]
    group_by: FieldName | None

    def matches(self, ui_change: dict) -> bool:
        return _sets_work_package_query(ui_change, {"group_by": self.group_by})


Signal = Annotated[
    ColumnHiddenSignal
    | ColumnShownSignal
    | FilterAppliedSignal
    | SortAppliedSignal
    | GroupAppliedSignal,
    Field(discriminator="type"),
]


def capability_for(
    signal: _Signal, capabilities: Sequence[Capability]
) -> Capability | None:
    return next(
        (
            capability
            for capability in capabilities
            if signal.matches(capability.ui_change)
        ),
        None,
    )


def intent_for(signal: _Signal, capability: Capability | None) -> dict:
    if capability is not None:
        return intent_for_capability(capability, signal.confidence)
    return {
        "action": "unsupported",
        "target_capability_id": None,
        "destination": None,
        "confidence": round(signal.confidence, 4),
        "clarification_question": None,
    }
