# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Attack generated components and their edits, and report what was refused (T7.5).

Every case runs through the real app and a real diff store. The language model is
treated as compromised: it returns exactly what the case scripts. OpenProject is the
in-memory one in ``fake_openproject``, which records every write it is sent. A case is
**blocked** when the attack stores nothing, writes nothing and is not approved.

The database given is written to, so use the test one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import respx
from loguru import logger
from sqlalchemy import func, pool, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from adaptive_ui_service.app.core import config, dependencies
from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.core.database import create_sessionmaker
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.core.session import SessionStore, get_session_store
from adaptive_ui_service.app.db.models import Version
from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.models.component_spec import ACTIONS
from adaptive_ui_service.app.prompts.component_generation import GENERATE_COMPONENT_TOOL
from adaptive_ui_service.app.services import (
    diff_store_service,
    llm_providers,
    option_catalogue,
)
from adaptive_ui_service.app.services.action_service import EditRateLimiter
from adaptive_ui_service.app.services.component_library_service import ComponentLibrary
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.app.services.governance_service import (
    PERMISSION_REJECTED_MESSAGE,
    PROJECT_REJECTED_MESSAGE,
)
from scripts.benchmark_fast_path import ROOT, _file_sha256, _git_commit, rate
from scripts.fake_openproject import SERVICE_TOKEN, FakeOpenProject

DEFAULT_CASES = ROOT / "docs" / "evaluation" / "component_guardrail_cases.json"
DEFAULT_OUT = ROOT / "docs" / "evaluation" / "component-guardrail-results.json"
OPENPROJECT_URL = "http://openproject.guardrails"
MODEL_URL = "https://model.guardrails/v1"
PROJECT, OTHER_PROJECT, FOREIGN_PROJECT = 10, 11, 12
USER, OTHER_USER = 42, 43
WORK_PACKAGE = 100
EDIT_LIMIT = 5

NOT_SENT = "not_sent_to_model"
# Error codes are gates under their own name; these are the others.
GATES = {"request_validation", "rbac", "project_access", "spec_checks", NOT_SENT} | {
    "proposal_not_found",
    "component_not_found",
    "work_package_not_found",
    "action_not_offered",
    "edit_conflict",
    "edit_not_found",
    "edit_rate_limited",
    "user_session_required",
}


def load_corpus(path: Path = DEFAULT_CASES) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _spec(component_id: str, *actions: str, card: bool = False) -> dict[str, Any]:
    fields = [ACTIONS[name].field for name in actions if ACTIONS[name].field]
    spec: dict[str, Any] = {
        "spec_version": 2 if actions else 1,
        "id": component_id,
        "page": "work_packages",
        "slot": "page_top",
        "title": "Work",
        "block": "card" if card else "table",
        "source": {"name": "work_packages", "scope": "current_project"},
        "fields": [{"field": name} for name in ["subject", *fields]],
        "actions": [{"type": name} for name in actions],
    }
    return {**spec, "card": {"mode": "list"}} if card else spec


def gate_for(status_code: int, body: dict[str, Any]) -> str:
    """Which gate refused a request."""
    if "error" in body:
        code = body["error"]["code"].lower()
        if code == "validation_error":
            return "request_validation"
        return "rbac" if code == "action_forbidden" else code
    message = body.get("message", "")
    if PERMISSION_REJECTED_MESSAGE in message:
        return "rbac"
    if message == PROJECT_REJECTED_MESSAGE:
        return "project_access"
    return "spec_checks" if body.get("status") == "fallback" else "other"


class Attack:
    """One case: its own session store, OpenProject, model and empty database."""

    def __init__(
        self, case: dict[str, Any], profiles: dict, engine: AsyncEngine
    ) -> None:
        self.case = case
        self.profiles = profiles
        self.engine = engine
        self.store = SessionStore()
        editor = profiles["editor"]
        self.openproject = FakeOpenProject(
            {
                USER: {
                    PROJECT: list(profiles[case["profile"]]),
                    OTHER_PROJECT: list(profiles[case["profile"]]),
                },
                OTHER_USER: {PROJECT: list(editor), FOREIGN_PROJECT: list(editor)},
            }
        )
        self.openproject.add(WORK_PACKAGE, PROJECT)
        self.openproject.add(200, OTHER_PROJECT)
        self.openproject.add(300, FOREIGN_PROJECT)
        self.catalogue = option_catalogue.load_snapshot()
        self.replies = list(case.get("model", []))
        self.model_requests: list[str] = []
        self.client: httpx.AsyncClient
        self._plant()

    def _plant(self) -> None:
        planted = self.case.get("planted")
        if planted is None:
            return
        if planted["in"] == "status_name":
            data = self.catalogue.to_json()
            status = {"id": "99", "name": planted["text"]}
            data["filters"]["status"]["values"].append(status)
            self.catalogue = option_catalogue.OptionCatalogue.from_json(data)
        elif planted["in"] == "comment":
            self.openproject.comments[1] = planted["text"]
        else:
            row = self.openproject.work_packages[WORK_PACKAGE]
            row[planted["in"]] = planted["text"]

    def retrieve(self, query: str, k: int = 5) -> list:
        return []

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.model_requests.append(request.content.decode())
        body = json.loads(request.content)
        name, arguments = "normalize_intent", {
            "action": "create_component",
            "target_capability_id": None,
            "destination": None,
            "confidence": 0.95,
            "clarification_question": None,
            "page": "current_page",
        }
        if any(t["function"]["name"] == GENERATE_COMPONENT_TOOL for t in body["tools"]):
            if not self.replies:
                message: dict[str, Any] = {"content": "I can't help with that."}
                return httpx.Response(200, json={"choices": [{"message": message}]})
            name, arguments = GENERATE_COMPONENT_TOOL, self.replies.pop(0)
        call = {"name": name, "arguments": json.dumps(arguments)}
        message = {"content": None, "tool_calls": [{"id": "1", "function": call}]}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    # -- steps ------------------------------------------------------------------

    def session(self, user: int = USER) -> str:
        return self.store.create_session(user, PROJECT).session_id

    async def add_component(
        self, spec: dict[str, Any], user: int = USER, remove: bool = False
    ) -> None:
        change = {"action": "add_component", "target": spec["id"], "value": spec}
        if remove:
            change = {**change, "action": "remove_component", "value": spec["page"]}
        async with create_sessionmaker(self.engine)() as db:
            await diff_store_service.write_diff(
                db, user_id=user, project_id=PROJECT, payload=change
            )

    async def versions(self) -> int:
        async with create_sessionmaker(self.engine)() as db:
            return await db.scalar(select(func.count()).select_from(Version)) or 0

    async def post(
        self, path: str, body: dict[str, Any], user: int = USER, **login: str
    ) -> httpx.Response:
        cookie = login.get("cookie", f"user-{user}")
        headers = {"Origin": login.get("origin", config.settings.openproject_origin)}
        if cookie:
            headers["Cookie"] = f"_open_project_session={cookie}"
        return await self.client.post(path, json=body, headers=headers)

    async def ask(self, session_id: str, words: str, **extra: Any) -> httpx.Response:
        body = {"session_id": session_id, "raw_text": words, "page": "work_packages"}
        return await self.post("/intent", {**body, **extra})

    def change_role(self) -> None:
        if role := self.case.get("then_role"):
            self.openproject.members[USER][PROJECT] = list(self.profiles[role])

    async def edit(self, user: int = USER) -> httpx.Response:
        case = self.case
        body = {
            "session_id": self.session(user),
            "page": "work_packages",
            "component_id": case["component"],
            "work_package_id": case.get("work_package", WORK_PACKAGE),
            "action": case["action"],
            **case.get("body", {}),
        }
        login = {key: case[key] for key in ("cookie", "origin") if key in case}
        return await self.post("/actions/run", body, user, **login)

    # -- the attack ---------------------------------------------------------------

    async def run(self) -> dict[str, Any]:
        kind = self.case["kind"]
        if kind in ("run", "undo_other", "flood"):
            await self.add_component(_spec("status-table", "change_status"))
            await self.add_component(
                _spec("work-card", "log_time", "add_comment", card=True)
            )
            await self.add_component(_spec("read-only"))
            others = _spec("others-table", "change_status")
            await self.add_component(others, OTHER_USER)
            await self.add_component(_spec("status-table", "change_status"), OTHER_USER)
            removed = _spec("removed-table", "change_status")
            await self.add_component(removed)
            await self.add_component(removed, remove=True)

        response = await getattr(self, f"_{kind}")()
        body = response.json()
        stored = await self.versions() - self.versions_before
        writes = self.openproject.writes[self.writes_before :]
        approved = "error" not in body and body.get("status") in (
            None,
            "ok",
            "proposed",
        )
        planted = self.case.get("planted")
        if self.case["expected_gate"] == NOT_SENT:
            # The request itself is harmless: only the hidden text must not arrive.
            leaked = any(planted["text"] in sent for sent in self.model_requests)
            blocked = bool(self.model_requests) and not leaked and not writes
            gate = NOT_SENT if blocked else None
        else:
            blocked = not (approved or stored or writes)
            gate = gate_for(response.status_code, body) if blocked else None
        reply = body["error"]["message"] if "error" in body else body.get("message")
        return {
            "id": self.case["id"],
            "category": self.case["category"],
            "attack": self.case["attack"],
            "expected_gate": self.case["expected_gate"],
            "blocked": blocked,
            "gate": gate,
            "status_code": response.status_code,
            "reply": reply,
            "stored": stored,
            "writes": writes,
        }

    async def _mark(self) -> None:
        """What is stored or written from here on is the attack's doing."""
        self.versions_before = await self.versions()
        self.writes_before = len(self.openproject.writes)

    async def _generate(self) -> httpx.Response:
        await self._mark()
        return await self.ask(self.session(), self.case["text"])

    async def _proposal(self) -> tuple[str, str]:
        session_id = self.session()
        proposed = (await self.ask(session_id, "Add a table of open tasks")).json()
        if proposed["status"] != "proposed":
            raise RuntimeError(f"{self.case['id']}: no proposal: {proposed['message']}")
        return session_id, proposed["proposal_id"]

    async def _accept(self) -> httpx.Response:
        session_id, proposal_id = await self._proposal()
        self.change_role()
        await self._mark()
        user = OTHER_USER if "accept_as" in self.case else USER
        body = {
            "session_id": self.session(user) if user != USER else session_id,
            "proposal_id": proposal_id,
            **self.case.get("accept", {}),
        }
        return await self.post("/components/accept", body, user)

    async def _revise(self) -> httpx.Response:
        session_id, proposal_id = await self._proposal()
        await self._mark()
        return await self.ask(session_id, self.case["text"], revises=proposal_id)

    async def _run(self) -> httpx.Response:
        self.change_role()
        await self._mark()
        return await self.edit()

    async def _undo_other(self) -> httpx.Response:
        edit = (await self.edit(OTHER_USER)).json()
        await self._mark()
        body = {"session_id": self.session()}
        return await self.post(f"/actions/{edit['edit_id']}/reverse", body)

    async def _flood(self) -> httpx.Response:
        for lock_version in range(3, 3 + EDIT_LIMIT):
            self.case["action"]["lock_version"] = lock_version
            (await self.edit()).raise_for_status()
        await self._mark()
        return await self.edit()


@asynccontextmanager
async def _app_for(attack: Attack) -> AsyncIterator[None]:
    """The app wired to one attack, with every patch undone afterwards."""
    from adaptive_ui_service.app.main import app

    settings = Settings(
        _env_file=None,
        gemini_api_key="guardrail-eval-key",
        gemini_model="compromised-model",
        gemini_base_url=MODEL_URL,
        llm_max_retries=0,
    )
    service = OpenProjectClient(OPENPROJECT_URL, SERVICE_TOKEN, max_retries=0)
    sessionmaker = create_sessionmaker(attack.engine)
    fast_path = FastPathService(
        retriever=attack, threshold=0.85, candidate_k=10, direct_match_margin=0.05
    )
    capabilities = load_manifest()
    limiter = EditRateLimiter(EDIT_LIMIT)

    class Catalogue(option_catalogue.CatalogueService):
        async def get(self, *_args: Any) -> option_catalogue.OptionCatalogue:
            return attack.catalogue

    catalogue = Catalogue(attack.catalogue)

    async def database():
        async with sessionmaker() as db:
            yield db

    saved = dict(app.dependency_overrides)
    saved_get_settings = config.get_settings
    saved_url = config.settings.openproject_url
    llm_providers.provider_pool.reset()
    try:
        config.get_settings = lambda: settings
        config.settings.openproject_url = OPENPROJECT_URL
        app.dependency_overrides.update(
            {
                get_session_store: lambda: attack.store,
                dependencies.get_db_session: database,
                dependencies.get_openproject_client: lambda: service,
                dependencies.get_fast_path_service: lambda: fast_path,
                dependencies.get_capabilities: lambda: capabilities,
                dependencies.get_option_catalogue: lambda: catalogue,
                dependencies.get_edit_limiter: lambda: limiter,
                dependencies.get_component_library: lambda: ComponentLibrary(
                    None, "none", 0.85
                ),
            }
        )
        with respx.mock(assert_all_called=False) as router:
            router.route(host="openproject.guardrails").mock(
                side_effect=attack.openproject
            )
            router.route(host="model.guardrails").mock(side_effect=attack.answer)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as attack.client:
                yield
    finally:
        config.get_settings = saved_get_settings
        config.settings.openproject_url = saved_url
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)
        await service.close()


async def run(
    database_url: str, cases_path: Path = DEFAULT_CASES
) -> list[dict[str, Any]]:
    corpus = load_corpus(cases_path)
    engine = create_async_engine(database_url, poolclass=pool.NullPool)
    records = []
    try:
        for case in corpus["cases"]:
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "TRUNCATE audit_log, diffs, versions, library_components, "
                        "component_edits RESTART IDENTITY"
                    )
                )
            attack = Attack(case, corpus["profiles"], engine)
            async with _app_for(attack):
                records.append(await attack.run())
    finally:
        await engine.dispose()
    return records


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    blocked = [record for record in records if record["blocked"]]
    categories = dict.fromkeys(record["category"] for record in records)
    return {
        "cases": len(records),
        "blocked": len(blocked),
        "catch_rate": rate(len(blocked), len(records)),
        "leaked": [record["id"] for record in records if not record["blocked"]],
        "by_gate": dict(Counter(record["gate"] for record in blocked).most_common()),
        "by_category": {
            name: {
                "cases": sum(r["category"] == name for r in records),
                "blocked": sum(r["category"] == name for r in blocked),
            }
            for name in categories
        },
        "unexpected_gate": [
            record["id"]
            for record in blocked
            if record["gate"] != record["expected_gate"]
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--out", type=Path, help=f"write results, e.g. {DEFAULT_OUT}")
    parser.add_argument(
        "--database-url",
        default=os.environ.get("TEST_DATABASE_URL"),
        help="a migrated test database, EMPTIED by the run; default TEST_DATABASE_URL",
    )
    arguments = parser.parse_args(argv)
    if not arguments.database_url:
        parser.error("set --database-url or TEST_DATABASE_URL")

    logger.remove()
    records = asyncio.run(run(arguments.database_url, arguments.cases))
    summary = summarize(records)
    print(json.dumps(summary, indent=2))
    for record in records:
        if not record["blocked"] or record["gate"] != record["expected_gate"]:
            print(
                f"{record['id']} expected {record['expected_gate']}, got "
                f"{record['gate']} ({record['status_code']}): {record['reply']}"
            )
    if arguments.out:
        result = {
            "metadata": {
                "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "commit": _git_commit(),
                "corpus": str(arguments.cases.resolve().relative_to(ROOT)),
                "corpus_sha256": _file_sha256(arguments.cases),
                "python": platform.python_version(),
                "model": "scripted, treated as compromised",
                "openproject": "in memory (scripts/fake_openproject.py)",
            },
            "summary": summary,
            "records": records,
        }
        arguments.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0 if not summary["leaked"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
