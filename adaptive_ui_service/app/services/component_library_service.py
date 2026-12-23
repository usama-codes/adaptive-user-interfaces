# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Each user's library of accepted components (T6.3).

Asking again for a component the user accepted reuses its spec without a language
model. Every query is limited to one user's entries.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol

import numpy as np
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from adaptive_ui_service.app.db.models import LibraryComponent
from adaptive_ui_service.app.services.component_generation_service import (
    GenerationOutcome,
    component_capability,
)
from adaptive_ui_service.app.services.component_options import resolve_spec
from adaptive_ui_service.app.services.data_sources import (
    CURRENT_PROJECT,
    spec_violation,
)
from adaptive_ui_service.app.services.governance_service import (
    validate_component_spec,
    violation_message,
)
from adaptive_ui_service.app.services.option_catalogue import (
    OptionCatalogue,
    OptionError,
)
from adaptive_ui_service.app.services.permissions_service import ProjectAccess

# The newest entries searched for one request.
MAX_ENTRIES = 200
FIXED_DATE_OPERATORS = frozenset({"=d", "<>d", ">d", "<d"})

_PHRASES = (
    (re.compile(r"\bmy page\b"), " my_page "),
    (re.compile(r"\b(show|give|get|make|build|bring) me\b"), " "),
    (re.compile(r"\b(can|could|would) you\b|\bi(?:'d| would) like\b"), " "),
    (re.compile(r"\bi (want|need)\b"), " "),
)
_WORD = re.compile(r"[^\W_]+(?:['_-][^\W_]+)*")
_FILLER = frozenset(
    "a an and add again as at back bring build can create display for get give here "
    "in is it make of on page please put restore see show that the there this to "
    "view which with".split()
)
# These change what the next word means: "by status", "not assigned".
_RELATIONS = frozenset(
    "after before by except excluding from no not over per since than under until "
    "without".split()
)


class TextEmbedder(Protocol):
    def embed(self, text: str) -> np.ndarray | None: ...


@dataclass(frozen=True)
class LibraryHit:
    spec: dict[str, Any]
    score: float


def meaning(text: str) -> tuple[str, ...]:
    """The words that decide what a request asks for, in a comparable form.

    Embeddings score "the 5 newest" and "the 10 newest", or "assigned" and "not
    assigned", above any useful threshold, so reuse also needs these to be equal.
    """
    text = text.casefold().replace("’", "'")
    for pattern, replacement in _PHRASES:
        text = pattern.sub(replacement, text)
    words: list[str] = []
    relation = ""
    for word in _WORD.findall(text):
        if word in _RELATIONS:
            relation += f"{word}:"
        elif word not in _FILLER:
            stem = word[:-1] if len(word) > 3 and word.endswith("s") else word
            words.append(relation + stem)
            relation = ""
    if relation:
        words.append(relation)
    return tuple(sorted(words))


def _request_key(text: str, page: str | None) -> str:
    normalized = " ".join(text.casefold().split())
    return hashlib.sha256(f"{page or ''}\n{normalized}".encode()).hexdigest()


def _is_current(
    entry: LibraryComponent, page: str | None, project_id: int | None, today: date
) -> bool:
    """Whether the spec still means what the request says, asked here and now."""
    source = entry.spec["source"]
    # "here" was another page then.
    if page and entry.page and page != entry.page == entry.spec["page"]:
        return False
    if project_id is None and source.get("scope", CURRENT_PROJECT) == CURRENT_PROJECT:
        return False
    # "before Friday" was turned into a date on the day it was asked.
    dated = any(
        item["operator"] in FIXED_DATE_OPERATORS for item in source.get("filters", [])
    )
    return not dated or entry.updated_at.astimezone().date() == today


def reapply(
    spec: dict[str, Any], catalogue: OptionCatalogue, access: ProjectAccess
) -> GenerationOutcome | None:
    """The stored spec checked for the current project and the user's roles now.

    None when it can't be used here, for example because it filters by a version of
    another project, so the request is generated again.
    """
    if not validate_component_spec(spec).passed:
        return None
    violation = spec_violation(spec, access)
    if violation:
        return GenerationOutcome(
            status="rejected", message=violation_message(violation)
        )
    try:
        resolved = resolve_spec(spec, catalogue, access)
    except OptionError as error:
        logger.bind(reason=str(error)).info("library_component_not_reusable")
        return None
    return GenerationOutcome(
        status="generated", capability=component_capability(resolved)
    )


class ComponentLibrary:
    def __init__(
        self, embedder: TextEmbedder | None, model_name: str, threshold: float
    ) -> None:
        self._embedder = embedder
        self._model_name = model_name
        self._threshold = threshold

    async def _embed(self, text: str) -> np.ndarray | None:
        if self._embedder is None:
            return None
        return await run_in_threadpool(self._embedder.embed, text)

    async def save(
        self,
        db: AsyncSession,
        *,
        user_id: int,
        request_text: str,
        page: str | None,
        spec: dict[str, Any],
    ) -> None:
        """Keep an accepted component; the same request again replaces its spec."""
        vector = await self._embed(request_text)
        values = {
            "request_text": request_text,
            "spec": spec,
            "embedding": vector.tolist() if vector is not None else None,
            "embedding_model": self._model_name if vector is not None else None,
        }
        statement = insert(LibraryComponent).values(
            user_id=user_id,
            request_key=_request_key(request_text, page),
            page=page,
            **values,
        )
        async with db.begin():
            await db.execute(
                statement.on_conflict_do_update(
                    constraint="uq_library_components_request",
                    set_={**values, "updated_at": func.now()},
                )
            )

    async def find(
        self,
        db: AsyncSession,
        *,
        user_id: int,
        request_text: str,
        page: str | None,
        project_id: int | None,
        today: date | None = None,
    ) -> LibraryHit | None:
        """The user's own component for this request, or None.

        A database error is logged and counts as no hit: the request can still be
        answered without the library.
        """
        try:
            async with db.begin():
                entries = (
                    await db.scalars(
                        select(LibraryComponent)
                        .where(LibraryComponent.user_id == user_id)
                        .order_by(LibraryComponent.updated_at.desc())
                        .limit(MAX_ENTRIES)
                    )
                ).all()
                db.expunge_all()
        except (SQLAlchemyError, OSError) as error:
            logger.bind(error=type(error).__name__).warning("library_unavailable")
            return None

        words = meaning(request_text)
        usable = [
            entry
            for entry in entries
            if meaning(entry.request_text) == words
            and _is_current(entry, page, project_id, today or date.today())
        ]
        if not usable:
            return None
        return await self._closest(request_text, usable)

    async def _closest(
        self, request_text: str, entries: Sequence[LibraryComponent]
    ) -> LibraryHit | None:
        same_text = " ".join(request_text.casefold().split())
        for entry in entries:
            if " ".join(entry.request_text.casefold().split()) == same_text:
                return LibraryHit(spec=entry.spec, score=1.0)

        entries = [e for e in entries if e.embedding_model == self._model_name]
        query = await self._embed(request_text) if entries else None
        if query is None:
            return None
        scores = [float(np.dot(query, np.asarray(e.embedding))) for e in entries]
        best = int(np.argmax(scores))
        if scores[best] < self._threshold:
            return None
        return LibraryHit(spec=entries[best].spec, score=min(scores[best], 1.0))
