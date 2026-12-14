# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator

from adaptive_ui_service.app.models.capability import Capability


class FastPathStatus(StrEnum):
    HIT = "hit"
    LOW_CONFIDENCE = "low_confidence"
    PERMISSION_FILTERED = "permission_filtered"


class ScoredCapability(BaseModel):
    capability: Capability
    score: float


class FastPathResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: FastPathStatus
    capability: Capability | None = None
    score: float | None = None

    @model_validator(mode="after")
    def validate_status_fields(self) -> Self:
        has_capability = self.capability is not None
        has_score = self.score is not None

        if self.status == FastPathStatus.HIT and not (has_capability and has_score):
            raise ValueError("A hit requires both a capability and a score")
        if self.status == FastPathStatus.PERMISSION_FILTERED and (
            has_capability or has_score
        ):
            raise ValueError("A permission-filtered result cannot expose a candidate")
        if self.status == FastPathStatus.LOW_CONFIDENCE and (
            has_capability != has_score
        ):
            raise ValueError(
                "A low-confidence result must provide both candidate fields or neither"
            )

        return self
