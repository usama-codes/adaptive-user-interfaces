# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Accepting components, and reusing them from the user's own library (T6.3)."""

import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import numpy as np
import pytest
import pytest_asyncio
import respx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from adaptive_ui_service.app.core import config, dependencies
from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.core.database import create_sessionmaker
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import (
    MAX_PROPOSALS,
    ComponentProposal,
    Session,
    SessionStore,
    get_session_store,
)
from adaptive_ui_service.app.db.models import Diff, LibraryComponent, Version
from adaptive_ui_service.app.main import app
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.retrieval import ScoredCapability
from adaptive_ui_service.app.services import option_catalogue
from adaptive_ui_service.app.services.component_generation_service import (
    GENERATE_COMPONENT_TOOL,
)
from adaptive_ui_service.app.services.component_library_service import (
    ComponentLibrary,
    meaning,
)
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.tests.postgres import requires_postgres

OPENPROJECT_URL = "http://openproject.test"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
USER = 42
OTHER_USER = 43
PROJECT = 10
OTHER_PROJECT = 11
REQUEST = "Add a card with my overdue work packages here"
OVERDUE: dict[str, Any] = {
    "title": "My overdue work packages",
    "page": "work_packages",
    "slot": "page_top",
    "block": "card",
    "card": {"mode": "count"},
    "source": "work_packages",
    "scope": "current_project",
    "filters": [
        {"field": "assignee", "operator": "=", "values": ["me"]},
        {"field": "dueDate", "operator": "<t-", "values": ["1"]},
    ],
    "fields": [{"field": "id"}],
}


# -- when two requests mean the same ------------------------------------------


@pytest.mark.parametrize(
    "again",
    [
        "add a card with my overdue work packages here",
        "Can you put a card with my overdue work packages here?",
        "Show me my overdue work package card again",
        "Bring back the card of my overdue work packages",
    ],
)
def test_other_wording_of_the_same_request(again: str) -> None:
    assert meaning(again) == meaning(REQUEST)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("A list of the 5 newest bugs", "A list of the 10 newest bugs"),
        ("Show my overdue tasks as a card", "Show all overdue tasks as a card"),
        ("a list of tasks assigned to me", "a list of tasks not assigned to me"),
        ("tasks created before June 1", "tasks created after June 1"),
        ("a chart of types by status", "a chart of statuses by type"),
        ("time entries this week in a list", "time entries last week in a list"),
        ("a card on my page with overdue tasks", "a card with my overdue tasks"),
        ("Add my overdue tasks card", "Remove my overdue tasks card"),
        ("Add my overdue tasks card", "Don't show my overdue tasks card"),
    ],
)
def test_requests_that_differ_in_meaning(first: str, second: str) -> None:
    assert meaning(first) != meaning(second)


def test_only_the_newest_proposals_are_kept(session_store: SessionStore) -> None:
    session: Session = session_store.create_session(USER)
    proposal = ComponentProposal("a card", {}, None, None)

    ids = [session.add_proposal(proposal) for _ in range(MAX_PROPOSALS + 1)]

    assert list(session.proposals) == ids[1:]


# -- through the API ----------------------------------------------------------


class StubEmbedder:
    """Every text gets the same vector unless a test names another one."""

    def __init__(self) -> None:
        self.vectors: dict[str, list[float]] = {}

    def embed(self, text: str) -> np.ndarray:
        return np.asarray(self.vectors.get(text, [1.0, 0.0]), dtype=np.float32)


class Harness:
    def __init__(self, client: httpx.AsyncClient, store: SessionStore) -> None:
        self.client = client
        self.store = store
        self.embedder = StubEmbedder()
        self.permissions = ["view_work_packages"]
        self.memberships = [PROJECT, OTHER_PROJECT]
        self.candidates: list[ScoredCapability] = []
        self.component = OVERDUE
        self.model_calls = 0
        self.generation_requests: list[dict[str, Any]] = []

    def retrieve(self, query: str, k: int = 5) -> list[ScoredCapability]:
        return self.candidates[:k]

    def session(self, user: int = USER, project: int | None = PROJECT) -> str:
        return self.store.create_session(user, project_id=project).session_id

    def _model(self, request: httpx.Request) -> httpx.Response:
        self.model_calls += 1
        tools = [t["function"]["name"] for t in json.loads(request.content)["tools"]]
        if GENERATE_COMPONENT_TOOL in tools:
            messages = json.loads(request.content)["messages"]
            self.generation_requests.append(json.loads(messages[1]["content"]))
            call = {"name": GENERATE_COMPONENT_TOOL, "arguments": self.component}
        else:
            intent = {
                "action": "create_component",
                "target_capability_id": None,
                "destination": None,
                "confidence": 0.95,
                "clarification_question": None,
            }
            call = {"name": "normalize_intent", "arguments": intent}
        function = {**call, "arguments": json.dumps(call["arguments"])}
        return httpx.Response(
            200,
            json={"choices": [{"message": {"tool_calls": [{"function": function}]}}]},
        )

    async def post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        memberships = [
            {
                "_links": {"project": {"href": f"/api/v3/projects/{project}"}},
                "_embedded": {"roles": [{"id": 3}]},
            }
            for project in self.memberships
        ]
        with respx.mock(assert_all_called=False) as mock:
            mock.post(GEMINI_URL).mock(side_effect=self._model)
            mock.get(f"{OPENPROJECT_URL}/api/v3/memberships").mock(
                return_value=httpx.Response(
                    200, json={"_embedded": {"elements": memberships}}
                )
            )
            mock.get(f"{OPENPROJECT_URL}/api/v3/roles/3").mock(
                return_value=httpx.Response(
                    200, json={"id": 3, "permissions": self.permissions}
                )
            )
            mock.route(host="openproject.test").mock(return_value=httpx.Response(404))
            return await self.client.post(path, json=body)

    async def ask(
        self,
        text: str = REQUEST,
        *,
        session_id: str | None = None,
        page: str | None = "work_packages",
        revises: str | None = None,
    ) -> dict[str, Any]:
        body = {
            "session_id": session_id or self.session(),
            "raw_text": text,
            "page": page,
        }
        if revises is not None:
            body["revises"] = revises
        response = await self.post("/intent", body)
        assert response.status_code == 200, response.text
        return response.json()

    async def accept(self, text: str = REQUEST, **asked: Any) -> dict[str, Any]:
        """Ask for a new component and accept it."""
        asked["session_id"] = asked.get("session_id") or self.session()
        proposed = await self.ask(text, **asked)
        assert proposed["status"] == "proposed", proposed
        response = await self.post(
            "/components/accept",
            {
                "session_id": asked["session_id"],
                "proposal_id": proposed["proposal_id"],
            },
        )
        assert response.status_code == 200, response.text
        self.model_calls = 0
        return response.json()


@pytest.fixture
def session_store() -> SessionStore:
    return SessionStore()


@pytest_asyncio.fixture
async def harness(
    db_engine: AsyncEngine,
    session_store: SessionStore,
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Harness]:
    settings = Settings(
        _env_file=None,
        gemini_api_key="test-gemini-key",
        gemini_model="gemini-test",
        slow_path_enabled=True,
    )
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    sessionmaker = create_sessionmaker(db_engine)
    openproject = OpenProjectClient(
        base_url=OPENPROJECT_URL, api_token="service-token", max_retries=0
    )

    async def test_db_session():
        async with sessionmaker() as db:
            yield db

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        harness = Harness(client, session_store)
        fast_path = FastPathService(
            retriever=harness, threshold=0.85, candidate_k=10, direct_match_margin=0.05
        )
        library = ComponentLibrary(harness.embedder, "stub", threshold=0.85)
        catalogue = option_catalogue.CatalogueService(option_catalogue.load_snapshot())
        app.dependency_overrides.update(
            {
                dependencies.get_db_session: test_db_session,
                get_session_store: lambda: session_store,
                dependencies.get_openproject_client: lambda: openproject,
                dependencies.get_fast_path_service: lambda: fast_path,
                dependencies.get_capabilities: lambda: capabilities,
                dependencies.get_option_catalogue: lambda: catalogue,
                dependencies.get_component_library: lambda: library,
            }
        )
        yield harness
        app.dependency_overrides.clear()
    await openproject.close()


async def rows(engine: AsyncEngine, model: type) -> list[Any]:
    async with create_sessionmaker(engine)() as db:
        return list((await db.scalars(select(model))).all())


@requires_postgres
@pytest.mark.asyncio
async def test_accepting_stores_the_component_and_a_library_entry(
    harness: Harness, db_engine: AsyncEngine
) -> None:
    session_id = harness.session()
    proposed = await harness.ask(session_id=session_id)
    assert (proposed["status"], proposed["version_id"]) == ("proposed", None)
    assert await rows(db_engine, Version) == []

    body = {"session_id": session_id, "proposal_id": proposed["proposal_id"]}
    accepted = (await harness.post("/components/accept", body)).json()

    assert accepted["status"] == "ok"
    assert accepted["message"] == (
        'Added "My overdue work packages", a card for the work packages page.'
    )
    assert accepted["ui_change"] == proposed["ui_change"]
    (version,) = await rows(db_engine, Version)
    assert str(version.version_id) == accepted["version_id"]
    assert (version.user_id, version.project_id) == (USER, PROJECT)
    (diff,) = await rows(db_engine, Diff)
    assert diff.payload == proposed["ui_change"]
    (entry,) = await rows(db_engine, LibraryComponent)
    assert (entry.user_id, entry.request_text) == (USER, REQUEST)
    assert entry.spec == proposed["ui_change"]["value"]
    assert (entry.embedding, entry.embedding_model) == ([1.0, 0.0], "stub")

    again = await harness.post("/components/accept", body)
    assert again.status_code == 404
    assert again.json()["error"]["code"] == "PROPOSAL_NOT_FOUND"


@requires_postgres
@pytest.mark.asyncio
async def test_a_proposal_belongs_to_its_session(
    harness: Harness, db_engine: AsyncEngine
) -> None:
    proposed = await harness.ask()

    response = await harness.post(
        "/components/accept",
        {"session_id": harness.session(), "proposal_id": proposed["proposal_id"]},
    )

    assert response.status_code == 404
    assert await rows(db_engine, Version) == []


@requires_postgres
@pytest.mark.asyncio
async def test_a_permission_lost_before_accepting_is_refused(
    harness: Harness, db_engine: AsyncEngine
) -> None:
    session_id = harness.session()
    proposed = await harness.ask(session_id=session_id)
    harness.permissions = ["view_news"]

    response = await harness.post(
        "/components/accept",
        {"session_id": session_id, "proposal_id": proposed["proposal_id"]},
    )

    assert response.json()["status"] == "rejected"
    assert await rows(db_engine, Version) == []
    assert await rows(db_engine, LibraryComponent) == []


@requires_postgres
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text", [REQUEST, "Can you put a card with my overdue work packages here?"]
)
async def test_asking_again_needs_no_language_model(
    harness: Harness, db_engine: AsyncEngine, text: str
) -> None:
    accepted = await harness.accept()
    rollback = await harness.post(
        f"/diffs/{accepted['version_id']}/rollback",
        {"session_id": harness.session()},
    )
    assert rollback.status_code == 200

    body = await harness.ask(text)

    assert harness.model_calls == 0
    assert (body["status"], body["proposal_id"]) == ("ok", None)
    assert body["ui_change"] == accepted["ui_change"]
    assert body["version_id"] is not None
    assert len(await rows(db_engine, Version)) == 2


@requires_postgres
@pytest.mark.asyncio
async def test_it_is_reused_in_another_project(
    harness: Harness, db_engine: AsyncEngine
) -> None:
    await harness.accept()

    body = await harness.ask(session_id=harness.session(project=OTHER_PROJECT))

    assert (body["status"], harness.model_calls) == ("ok", 0)
    assert body["ui_change"]["value"]["source"]["scope"] == "current_project"
    projects = {version.project_id for version in await rows(db_engine, Version)}
    assert projects == {PROJECT, OTHER_PROJECT}


@requires_postgres
@pytest.mark.asyncio
async def test_a_lost_permission_is_refused_not_reused(
    harness: Harness, db_engine: AsyncEngine
) -> None:
    await harness.accept()
    harness.permissions = ["view_news"]

    body = await harness.ask()

    assert (body["status"], harness.model_calls) == ("rejected", 0)
    assert '"View work packages"' in body["message"]
    assert (body["capability"], body["ui_change"]) == (None, None)
    assert len(await rows(db_engine, Version)) == 1


@requires_postgres
@pytest.mark.asyncio
async def test_another_users_library_is_never_searched(harness: Harness) -> None:
    await harness.accept()

    body = await harness.ask(session_id=harness.session(OTHER_USER))

    assert body["status"] == "proposed"
    assert harness.model_calls == 2


@requires_postgres
@pytest.mark.asyncio
async def test_different_words_are_generated_however_close_they_embed(
    harness: Harness,
) -> None:
    await harness.accept()

    body = await harness.ask("Add a card with all overdue work packages here")

    assert (body["status"], harness.model_calls) == ("proposed", 2)


@requires_postgres
@pytest.mark.asyncio
async def test_a_score_below_the_threshold_is_generated(harness: Harness) -> None:
    await harness.accept()
    text = "Show me my overdue work packages card"
    harness.embedder.vectors[text] = [0.8, 0.6]

    assert (await harness.ask(text))["status"] == "proposed"


@requires_postgres
@pytest.mark.asyncio
async def test_a_component_for_here_is_not_reused_on_another_page(
    harness: Harness,
) -> None:
    await harness.accept()

    assert (await harness.ask(page="boards"))["status"] == "proposed"
    # An older widget does not say which page it is on.
    assert (await harness.ask(page=None))["status"] == "ok"


@requires_postgres
@pytest.mark.asyncio
async def test_a_component_with_fixed_dates_lasts_one_day(
    harness: Harness, db_engine: AsyncEngine
) -> None:
    text = "Add a card counting work packages due before Friday"
    due = {"field": "dueDate", "operator": "<>d", "values": ["", "2026-12-24"]}
    harness.component = {**OVERDUE, "filters": [due]}
    await harness.accept(text)
    assert (await harness.ask(text))["status"] == "ok"

    async with create_sessionmaker(db_engine)() as db, db.begin():
        await db.execute(
            update(LibraryComponent).values(
                updated_at=LibraryComponent.updated_at - timedelta(days=2)
            )
        )

    assert (await harness.ask(text))["status"] == "proposed"


@requires_postgres
@pytest.mark.asyncio
async def test_a_value_this_project_lacks_is_generated_again(
    harness: Harness, db_engine: AsyncEngine
) -> None:
    await harness.accept()
    (entry,) = await rows(db_engine, LibraryComponent)
    entry.spec["source"]["filters"] = [
        {"field": "status", "operator": "=", "values": ["99999"]}
    ]
    async with create_sessionmaker(db_engine)() as db, db.begin():
        await db.execute(update(LibraryComponent).values(spec=entry.spec))

    assert (await harness.ask())["status"] == "proposed"


@requires_postgres
@pytest.mark.asyncio
async def test_accepting_the_same_request_again_replaces_the_entry(
    harness: Harness, db_engine: AsyncEngine
) -> None:
    first, second = harness.session(), harness.session()
    old = await harness.ask(session_id=first)
    harness.component = {**OVERDUE, "title": "Late work"}
    new = await harness.ask(session_id=second)
    for session_id, proposal in ((first, old), (second, new)):
        response = await harness.post(
            "/components/accept",
            {"session_id": session_id, "proposal_id": proposal["proposal_id"]},
        )
        assert response.status_code == 200

    (entry,) = await rows(db_engine, LibraryComponent)
    assert entry.spec["title"] == "Late work"


@requires_postgres
@pytest.mark.asyncio
async def test_a_better_direct_match_still_wins(
    harness: Harness, capabilities: list[Capability]
) -> None:
    await harness.accept()
    text = "Show me my overdue work packages card"
    harness.embedder.vectors[text] = [0.9, 0.436]
    harness.candidates = [ScoredCapability(capability=capabilities[1], score=0.95)]

    body = await harness.ask(text)

    assert body["capability"]["capability_id"] == capabilities[1].capability_id


@requires_postgres
@pytest.mark.asyncio
async def test_a_component_for_my_page_needs_no_project(
    harness: Harness, db_engine: AsyncEngine
) -> None:
    harness.component = {**OVERDUE, "page": "my_page", "scope": "all_projects"}
    text = "Add a card with my overdue work packages to My Page"

    accepted = await harness.accept(
        text, session_id=harness.session(project=None), page="my_page"
    )
    reused = await harness.ask(
        text, session_id=harness.session(project=None), page="my_page"
    )

    assert (accepted["status"], reused["status"]) == ("ok", "ok")
    assert {v.project_id for v in await rows(db_engine, Version)} == {0}


@pytest.mark.asyncio
async def test_a_database_error_means_no_hit() -> None:
    class BrokenDatabase:
        def begin(self):
            raise OSError("connection refused")

    library = ComponentLibrary(StubEmbedder(), "stub", threshold=0.85)

    hit = await library.find(
        BrokenDatabase(), user_id=USER, request_text=REQUEST, page=None, project_id=1
    )

    assert hit is None


# -- changing a proposal (T6.9) -----------------------------------------------


@requires_postgres
@pytest.mark.asyncio
async def test_changing_a_proposal_reads_it_and_proposes_again(
    harness: Harness, db_engine: AsyncEngine
) -> None:
    session_id = harness.session()
    first = await harness.ask(session_id=session_id)
    harness.component = {**OVERDUE, "title": "My overdue work, as a list"}
    harness.component.update(block="list", card=None)
    del harness.component["card"]
    harness.generation_requests.clear()

    changed = await harness.ask(
        "show it as a list", session_id=session_id, revises=first["proposal_id"]
    )

    assert changed["status"] == "proposed", changed
    assert changed["version_id"] is None
    assert changed["proposal_id"] not in (None, first["proposal_id"])
    assert changed["ui_change"]["value"]["block"] == "list"
    (context,) = harness.generation_requests
    assert context["request"] == "show it as a list"
    assert context["current_spec"] == first["ui_change"]["value"]
    assert context["page"] == "work_packages"
    assert await rows(db_engine, Version) == []

    session = harness.store.get_session(session_id)
    assert session.proposals[changed["proposal_id"]].request_text == REQUEST


@requires_postgres
@pytest.mark.asyncio
async def test_a_change_skips_the_library(harness: Harness) -> None:
    session_id = harness.session()
    await harness.accept(session_id=session_id)
    assert (await harness.ask(session_id=session_id))["status"] == "ok"
    first = await harness.ask("a chart of my late tasks", session_id=session_id)
    assert first["status"] == "proposed", first
    harness.generation_requests.clear()

    changed = await harness.ask(
        REQUEST, session_id=session_id, revises=first["proposal_id"]
    )

    assert changed["status"] == "proposed", changed
    assert len(harness.generation_requests) == 1


@requires_postgres
@pytest.mark.asyncio
async def test_changing_an_unknown_proposal_is_not_found(harness: Harness) -> None:
    response = await harness.post(
        "/intent",
        {
            "session_id": harness.session(),
            "raw_text": "show it as a list",
            "revises": "no-such-proposal",
        },
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PROPOSAL_NOT_FOUND"
