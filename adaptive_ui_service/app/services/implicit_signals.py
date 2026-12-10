# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Implicit intent signals (T4.7 spike).

The widget counts how the user works with the page and offers a change; this
turns the signal behind an accepted suggestion into a manifest capability. The
signal never carries a change of its own, so only manifest changes can result.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services.router import intent_for_capability

# OpenProject column ids whose manifest target differs (COLUMN_IDS in the widget).
_MANIFEST_COLUMNS = {"assignee": "assignedTo"}


class ColumnHiddenSignal(BaseModel):
    """The user removed `column` from the work-package table by hand in
    `occurrences` of their last `visits` visits."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["column_hidden"]
    column: str = Field(pattern=r"^[A-Za-z][\w-]*$", max_length=64)
    occurrences: int = Field(ge=1, le=1000)
    visits: int = Field(ge=1, le=1000)

    @model_validator(mode="after")
    def occurrences_within_visits(self) -> ColumnHiddenSignal:
        if self.occurrences > self.visits:
            # Not ValueError: the 422 handler cannot serialize an exception in ctx.
            raise PydanticCustomError(
                "occurrences_exceed_visits", "occurrences cannot exceed visits"
            )
        return self

    @property
    def confidence(self) -> float:
        return self.occurrences / self.visits


def capability_for(
    signal: ColumnHiddenSignal, capabilities: Sequence[Capability]
) -> Capability | None:
    target = _MANIFEST_COLUMNS.get(signal.column, signal.column)
    return next(
        (
            capability
            for capability in capabilities
            if capability.ui_change.get("action") == "set_column_visibility"
            and capability.ui_change.get("target") == target
            and capability.ui_change.get("value") is False
        ),
        None,
    )


def intent_for(signal: ColumnHiddenSignal, capability: Capability | None) -> dict:
    if capability is not None:
        return intent_for_capability(capability, signal.confidence)
    return {
        "action": "unsupported",
        "target_capability_id": None,
        "destination": None,
        "confidence": round(signal.confidence, 4),
        "clarification_question": None,
    }
