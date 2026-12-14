# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class LlmProvider(BaseModel):
    """An OpenAI-compatible chat completions endpoint with forced tool calls."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    base_url: str = Field(min_length=1)
    api_key: SecretStr
    model: str = Field(min_length=1)
    timeout: float | None = Field(default=None, gt=0)
    # Sent as `reasoning_effort` when set. Less thinking answers sooner; only
    # set it for a model that accepts the field (T5.9).
    reasoning_effort: str | None = Field(default=None, min_length=1)

    @property
    def endpoint(self) -> str:
        return f"{self.base_url.rstrip('/')}/chat/completions"
