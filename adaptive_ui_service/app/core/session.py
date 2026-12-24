# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any
from uuid import uuid4

from adaptive_ui_service.app.core.exceptions import SessionNotFoundError

SESSION_TTL = timedelta(minutes=30)
MAX_PROPOSALS = 20


@dataclass(frozen=True)
class ComponentProposal:
    """An approved component spec waiting for the user to accept it (T6.3)."""

    request_text: str
    spec: dict[str, Any]
    project_id: int | None
    current_page: str | None


@dataclass
class Session:
    session_id: str
    user_id: int
    created_at: datetime
    last_accessed: datetime
    project_id: int | None = None
    api_token: str | None = None
    proposals: dict[str, ComponentProposal] = field(default_factory=dict)
    # At most one component is suggested in a session (T7.2).
    component_suggested: bool = False

    def add_proposal(self, proposal: ComponentProposal) -> str:
        """Keep a proposal, dropping the oldest ones past the limit."""
        proposal_id = str(uuid4())
        self.proposals[proposal_id] = proposal
        while len(self.proposals) > MAX_PROPOSALS:
            del self.proposals[next(iter(self.proposals))]
        return proposal_id


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = Lock()

    def create_session(
        self,
        user_id: int,
        project_id: int | None = None,
        api_token: str | None = None,
    ) -> Session:
        now = datetime.now(timezone.utc)

        session = Session(
            session_id=str(uuid4()),
            user_id=user_id,
            created_at=now,
            last_accessed=now,
            project_id=project_id,
            api_token=api_token,
        )

        with self._lock:
            self._sessions[session.session_id] = session

        return session

    def get_session(self, session_id: str) -> Session | None:
        with self._lock:
            session = self._sessions.get(session_id)

            if session is None:
                return None

            if datetime.now(timezone.utc) - session.last_accessed >= SESSION_TTL:
                del self._sessions[session_id]
                return None

            return session

    def delete_session(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)

    def update_last_accessed(self, session_id: str) -> None:
        with self._lock:
            session = self._sessions.get(session_id)

            if session is None:
                return

            now = datetime.now(timezone.utc)

            if now - session.last_accessed >= SESSION_TTL:
                del self._sessions[session_id]
                return

            session.last_accessed = now


def require_session(store: SessionStore, session_id: str) -> Session:
    session = store.get_session(session_id)
    if session is None:
        raise SessionNotFoundError()
    store.update_last_accessed(session_id)
    return session


_session_store = SessionStore()


def get_session_store() -> SessionStore:
    return _session_store
