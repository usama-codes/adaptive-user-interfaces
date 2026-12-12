# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

MANIFEST_PATH = Path(__file__).parents[2] / "data" / "capability_manifest.json"


class Capability(BaseModel):
    capability_id: str
    name: str
    description: str
    category: str
    required_permissions: list[str]
    ui_change: dict[str, Any]
    # Ways a user might ask for this change. Each is embedded next to the
    # description, so short or casual requests still match.
    examples: list[str] = Field(default_factory=list)

    def index_texts(self) -> list[str]:
        """The texts embedded for this capability: its description, then examples."""
        texts = [self.description]
        for example in self.examples:
            text = example.strip()
            if text and text not in texts:
                texts.append(text)
        return texts

    @field_validator("capability_id")
    @classmethod
    def id_must_be_non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("capability_id must not be empty")
        return value


def load_manifest(path: Path = MANIFEST_PATH) -> list[Capability]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    capabilities = [Capability.model_validate(entry) for entry in raw]
    _assert_unique_ids(capabilities)
    return capabilities


def _assert_unique_ids(capabilities: list[Capability]) -> None:
    seen: set[str] = set()
    for capability in capabilities:
        if capability.capability_id in seen:
            raise ValueError(f"Duplicate capability_id: {capability.capability_id!r}")
        seen.add(capability.capability_id)
