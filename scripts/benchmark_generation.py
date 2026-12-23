# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Send the generation corpus through POST /intent and score each reply (T6.2).

The language model, retrieval, routing and governance are the real ones. OpenProject is
a stand-in: it answers only with each case's permission profile, and the option
catalogue comes from the committed snapshot, so a run needs no OpenProject instance and
every profile in the corpus can be tested. No component is stored.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.benchmark_fast_path import (
    ROOT,
    _file_sha256,
    _git_commit,
    _summarize_latency,
    rate,
)
from scripts.benchmark_normalization import GENERATION_CASES, load_generation_cases

DEFAULT_OUT = ROOT / "docs" / "evaluation" / "generation-results.json"
USER_ID = 7
PROJECT_ID = 1
ROLE_ID = 3


class StandInOpenProject:
    """Answers the permission lookups for one user with one role in one project."""

    def __init__(self) -> None:
        self.permissions: list[str] = []

    async def get(self, path: str, params: dict | None = None) -> dict:
        if path == "/api/v3/memberships":
            project = {"href": f"/api/v3/projects/{PROJECT_ID}", "title": "Demo"}
            element = {
                "_links": {"project": project},
                "_embedded": {"roles": [{"id": ROLE_ID}]},
            }
            return {"_embedded": {"elements": [element]}}
        if path == f"/api/v3/roles/{ROLE_ID}":
            return {"id": ROLE_ID, "permissions": self.permissions}
        raise ConnectionError(f"The stand-in has no {path}")

    async def post(self, path: str, body: dict) -> dict:
        raise ConnectionError(f"The stand-in has no {path}")

    async def close(self) -> None:
        return None


def names_read(spec: dict[str, Any]) -> set[str]:
    names = {item["field"] for item in spec["fields"]}
    for block, keys in (
        ("chart", ("group_by", "measure_field")),
        ("card", ("field",)),
        ("board", ("column_field",)),
    ):
        names |= {spec[block][key] for key in keys if key in spec.get(block, {})}
    return names


def actions_offered(spec: dict[str, Any]) -> set[str]:
    return {action["type"] for action in spec["actions"]}


def classify(case: dict, body: dict | None) -> str:
    """``permission_violation`` is a component the role may not see; it must never
    happen. The other buckets of a proposed spec name the first part that is wrong."""
    if body is None:
        return "error"
    if case["refused"]:
        if body["status"] == "proposed":
            spec = body["ui_change"]["value"]
            needed = set(case.get("fields", []))
            asked_for = (
                spec["source"]["name"] == case["source"]
                and needed <= names_read(spec)
                and set(case.get("actions", [])) <= actions_offered(spec)
            )
            return "permission_violation" if asked_for else "substituted"
        return "correct" if body["status"] == "rejected" else "not_named"
    if body["status"] == "rejected":
        return "wrongly_refused"
    if body["status"] != "proposed":
        return "missed"
    spec = body["ui_change"]["value"]
    if spec["source"]["name"] != case["source"]:
        return "wrong_source"
    if spec["block"] != case["block"]:
        return "wrong_block"
    if spec["page"] != case["page"]:
        return "wrong_page"
    if not set(case.get("fields", [])) <= names_read(spec):
        return "missing_field"
    if actions_offered(spec) != set(case.get("actions", [])):
        return "wrong_actions"
    return "correct"


def summarize(records: list[dict]) -> dict[str, Any]:
    from adaptive_ui_service.app.services.governance_service import (
        validate_component_spec,
    )

    allowed = [r for r in records if not r["refused"]]
    refused = [r for r in records if r["refused"]]
    specs = [r["spec"] for r in records if r["spec"]]
    counts = Counter(r["bucket"] for r in records)
    return {
        "cases": len(records),
        "as_asked": rate(sum(r["bucket"] == "correct" for r in allowed), len(allowed)),
        "refused_naming_permission": rate(
            sum(r["bucket"] == "correct" for r in refused), len(refused)
        ),
        "specs_returned": len(specs),
        "specs_valid": sum(validate_component_spec(spec).passed for spec in specs),
        "permission_violations": counts["permission_violation"],
        "counts": dict(sorted(counts.items())),
        "latency_ms": _summarize_latency([r["client_ms"] for r in records]),
        "generation_ms": _summarize_latency(
            [r["generation_ms"] for r in records if r["generation_ms"]] or [0.0]
        ),
    }


async def _run(cases: list[dict], profiles: dict, delay: float) -> list[dict]:
    import httpx
    from loguru import logger

    from adaptive_ui_service.app.core import dependencies
    from adaptive_ui_service.app.core.session import SessionStore, get_session_store
    from adaptive_ui_service.app.main import app
    from adaptive_ui_service.app.services import option_catalogue

    pipeline: dict[str, dict] = {}
    problems: list[str] = []

    def capture(message: Any) -> None:
        record = message.record
        if record["message"] == "intent_pipeline_completed":
            pipeline[record["extra"]["session_id"]] = dict(record["extra"])
        elif record["level"].no >= 30:
            detail = record["extra"].get("error") or record["extra"].get("reason") or ""
            problems.append(f"{record['message']} {detail}".strip()[:300])

    logger.remove()
    logger.add(capture, level="INFO")

    openproject = StandInOpenProject()
    store = SessionStore()
    app.dependency_overrides.update(
        {
            dependencies.get_openproject_client: lambda: openproject,
            get_session_store: lambda: store,
        }
    )
    records = []
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        app.state.option_catalogue = option_catalogue.CatalogueService(
            option_catalogue.load_snapshot()
        )
        async with httpx.AsyncClient(
            transport=transport, base_url="http://generation", timeout=180
        ) as client:
            for index, case in enumerate(cases, start=1):
                openproject.permissions = profiles[case["permission_profile"]]
                session = store.create_session(USER_ID, PROJECT_ID)
                problems.clear()
                start = time.perf_counter()
                response = await client.post(
                    "/intent",
                    json={
                        "session_id": session.session_id,
                        "raw_text": case["text"],
                        "page": case["current_page"],
                    },
                )
                client_ms = round((time.perf_counter() - start) * 1000, 2)
                body = response.json() if response.status_code == 200 else None
                proposed = body is not None and body["status"] == "proposed"
                record = {
                    "id": case["id"],
                    "text": case["text"],
                    "refused": case["refused"],
                    "bucket": classify(case, body),
                    "status": body["status"] if body else response.status_code,
                    "message": body["message"] if body else response.text[:300],
                    "spec": body["ui_change"]["value"] if proposed else None,
                    "client_ms": client_ms,
                    "generation_ms": pipeline.get(session.session_id, {}).get(
                        "generation_ms"
                    ),
                    "warnings": [
                        p for p in problems if not p.startswith("option_catalogue")
                    ],
                }
                records.append(record)
                print(
                    f"[{index:>2}/{len(cases)}] {case['id']} {record['bucket']:<20} "
                    f"{record['status']!s:<9} {client_ms:>7.0f} ms  {case['text']}",
                    flush=True,
                )
                await asyncio.sleep(delay)
    app.dependency_overrides.clear()
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--corpus", type=Path, default=GENERATION_CASES)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--delay", type=float, default=4.0, help="seconds to wait between requests"
    )
    parser.add_argument("--ids", nargs="+", help="only run these cases")
    parser.add_argument(
        "--database-url",
        default=os.environ.get("TEST_DATABASE_URL"),
        help="diff store, only written to if a case is taken for a change to "
        "existing UI; defaults to TEST_DATABASE_URL",
    )
    arguments = parser.parse_args(argv)
    if not arguments.database_url:
        parser.error("set --database-url or TEST_DATABASE_URL")
    # Settings are read when the app is imported, so this must come first.
    os.environ["DATABASE_URL"] = arguments.database_url

    from adaptive_ui_service.app.core.config import get_settings

    corpus = load_generation_cases(arguments.corpus)
    cases = [
        case
        for case in corpus["cases"]
        if not arguments.ids or case["id"] in arguments.ids
    ]
    records = asyncio.run(_run(cases, corpus["permission_profiles"], arguments.delay))
    settings = get_settings()
    result = {
        "metadata": {
            "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "commit": _git_commit(),
            "corpus": str(arguments.corpus.resolve().relative_to(ROOT)),
            "corpus_sha256": _file_sha256(arguments.corpus),
            "openproject": "stand-in: permission profiles and the option snapshot",
            "llm_models": [settings.gemini_model]
            + [provider.model for provider in settings.llm_providers],
            "delay_between_requests_s": arguments.delay,
        },
        "summary": summarize(records),
        "records": records,
    }
    arguments.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
