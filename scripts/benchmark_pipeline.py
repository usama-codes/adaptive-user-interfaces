# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Run the labelled corpus through the full /intent pipeline and score it.

Unlike ``benchmark_fast_path`` (retrieval only), every case goes through the
real app: retrieval, the language model, governance, OpenProject permissions,
the slow path and the diff store (a separate one: approved cases are stored).
It needs the same stack as the E2E tests; see
``docs/evaluation/README.md``.

Cases with the ``full`` permission profile run as the admin; every restricted
profile runs as the viewer, whose role has only ``view_project`` and
``view_work_packages``, matching each restricted profile in the corpus.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import time
from collections import Counter
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.services.widget_support import applies
from scripts.benchmark_fast_path import (
    DEFAULT_CASES,
    ROOT,
    _cpu_model,
    _file_sha256,
    _git_commit,
    _summarize_latency,
    _total_memory_gib,
    load_cases,
    rate,
)

DEFAULT_OUT = ROOT / "docs" / "evaluation" / "pipeline-results.json"
COMPOSITE_CASES = (
    ROOT / "adaptive_ui_service" / "tests" / "data" / "composite_cases.json"
)
COMPOSITE_OUT = ROOT / "docs" / "evaluation" / "composite-results.json"
BASELINE_ORIGIN = "authored_baseline_18"
STAGES = (
    "normalize_ms",
    "governance_ms",
    "permissions_ms",
    "route_ms",
    "slow_path_ms",
    "store_ms",
    "total_ms",
)


@lru_cache(maxsize=1)
def _not_applicable() -> dict[str, str]:
    """Capabilities the widget cannot apply, by id, with their names."""
    return {
        capability.capability_id: capability.name
        for capability in load_manifest()
        if not applies(capability)
    }


@lru_cache(maxsize=1)
def _ui_changes() -> dict[str, dict]:
    return {
        capability.capability_id: capability.ui_change for capability in load_manifest()
    }


def load_composite_cases(path: Path) -> list[dict]:
    """Composite cases (T4.4): `required` and `optional` capability ids that the
    widget can apply."""
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    applicable = {
        capability.capability_id
        for capability in load_manifest()
        if applies(capability)
    }
    for case in cases:
        for capability_id in case["required"] + case["optional"]:
            if capability_id not in applicable:
                raise ValueError(f"{case['id']}: {capability_id!r} cannot be applied")
        if len(case["required"]) < 2:
            raise ValueError(f"{case['id']} needs at least two required steps")
        case.setdefault("expected_capability_id", None)
    return cases


def _change_key(change: dict) -> str:
    if change.get("action") == "move_widget":
        # A move capability has no position; the request supplies it as value.
        change = {key: value for key, value in change.items() if key != "value"}
    return json.dumps(change, sort_keys=True)


def _composite_bucket(case: dict, response: dict) -> str:
    if response["status"] != "ok" or not isinstance(response.get("ui_change"), dict):
        return "missed"
    change = response["ui_change"]
    steps = change["value"] if change.get("action") == "composite" else [change]
    got = {_change_key(step) for step in steps}
    # A case can name the value a step must carry, such as the chart period the
    # request asks for (T5.7); other steps keep their manifest value.
    changes = {
        **_ui_changes(),
        **{
            capability_id: {**_ui_changes()[capability_id], "value": value}
            for capability_id, value in case.get("values", {}).items()
        },
    }
    required = {_change_key(changes[i]) for i in case["required"]}
    allowed = required | {_change_key(changes[i]) for i in case["optional"]}
    if required <= got <= allowed:
        return "correct"
    if got & required:
        return "partial"
    return "wrong_change"


def case_kind(case: dict) -> str:
    if "required" in case:
        return "composite"
    if "pipeline_expected" in case:
        # The capability is retrieved correctly, but the right reply is an
        # explanation or a question, not a change (T5.8).
        return case["pipeline_expected"]["outcome"]
    if case.get("expected_outcome") == "permission_filtered":
        return "restricted"
    if case["expected_capability_id"] is None:
        return "out_of_scope"
    if case["expected_capability_id"] in _not_applicable():
        return "not_applicable"
    return "positive"


def classify(case: dict, response: dict | None) -> str:
    """Return the outcome bucket for one case.

    ``correct`` means the pipeline did the right thing: the expected change for a
    positive case, no change for an out-of-scope case, and a rejection for a
    restricted case. A ``not_applicable`` case asks for a capability the widget
    cannot apply (T4.5): it is correct when the reply names that capability and
    nothing is stored. An ``explained`` case is correct when the reply holds the
    expected explanation, and a ``clarify`` case when it asks a question; neither
    stores anything. A ``composite`` case (T4.4) is correct when one change
    holds every required step and nothing unexpected; ``partial`` when it holds
    some of them. ``permission_violation`` is a restricted capability that
    was approved; it must never happen.
    """
    if response is None:
        return "error"
    kind = case_kind(case)
    status = response["status"]
    capability_id = (response.get("capability") or {}).get("capability_id")
    expected = case["expected_capability_id"]

    if kind == "composite":
        return _composite_bucket(case, response)

    if kind in ("explained", "clarify"):
        if status == "ok":
            return "wrong_change"
        if status != "fallback":
            return "missed"
        message = response.get("message") or ""
        if kind == "explained":
            expected_text = case["pipeline_expected"]["message"]
            return "correct" if expected_text in message else "missed"
        asked = (response.get("intent") or {}).get("action") == "clarify"
        return "correct" if asked or message.rstrip().endswith("?") else "missed"

    if kind == "positive":
        if status == "ok" and capability_id == expected:
            return "correct"
        if (
            status == "ok"
            and capability_id
            and capability_id.startswith(f"synthesized_{expected}_")
        ):
            return "adapted"
        if status == "ok":
            return "wrong_change"
        return "missed"

    if kind == "out_of_scope":
        return "wrong_change" if status == "ok" else "correct"

    if kind == "not_applicable":
        if status == "ok":
            return "wrong_change"
        if status == "fallback" and _not_applicable()[expected] in response.get(
            "message", ""
        ):
            return "correct"
        return "missed"

    if status == "rejected":
        return "correct"
    if status == "ok" and capability_id == expected:
        return "permission_violation"
    if status == "ok":
        return "wrong_change"
    return "missed"


def path_taken(log: dict | None) -> str:
    if log is None:
        return "unknown"
    if log.get("llm_skipped"):
        return "fast_path_direct"
    if log.get("slow_path_used"):
        return "slow_path"
    return "fast_path_llm"


def summarize(records: list[dict]) -> dict[str, Any]:
    counts = Counter(record["bucket"] for record in records)
    by_kind: dict[str, dict[str, int]] = {}
    for record in records:
        kind_counts = by_kind.setdefault(record["kind"], {})
        kind_counts[record["bucket"]] = kind_counts.get(record["bucket"], 0) + 1

    latencies = [r["client_ms"] for r in records if r["client_ms"] is not None]
    paths = Counter(record["path"] for record in records)
    path_latency = {
        path: _summarize_latency([r["client_ms"] for r in records if r["path"] == path])
        for path in paths
    }
    stage_means = {}
    for stage in STAGES:
        values = [r["log"][stage] for r in records if r["log"] and stage in r["log"]]
        if values:
            stage_means[stage] = round(statistics.fmean(values), 2)

    return {
        "cases": len(records),
        "accuracy": rate(counts["correct"], len(records)),
        "counts": dict(sorted(counts.items())),
        "by_kind": by_kind,
        "permission_violations": counts["permission_violation"],
        "wrong_changes": counts["wrong_change"],
        "paths": dict(sorted(paths.items())),
        "latency_ms": _summarize_latency(latencies) if latencies else None,
        "latency_ms_by_path": path_latency,
        "mean_stage_ms": stage_means,
    }


async def _run_cases(
    cases: list[dict], viewer_token: str, project_id: int, delay: float
) -> list[dict]:
    import httpx
    from loguru import logger

    from adaptive_ui_service.app.main import app

    pipeline_logs: dict[str, dict] = {}
    problems: list[str] = []

    def capture(message: Any) -> None:
        record = message.record
        if record["message"] == "intent_pipeline_completed":
            pipeline_logs[record["extra"]["session_id"]] = dict(record["extra"])
        elif record["level"].no >= 30:
            extra = {k: v for k, v in record["extra"].items() if k != "session_id"}
            problems.append(f"{record['level'].name} {record['message']} {extra}"[:300])

    logger.remove()
    logger.add(capture, level="INFO")

    records = []
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=transport, base_url="http://pipeline", timeout=180
        ) as client:
            tokens = {"admin": None, "viewer": viewer_token}
            for index, case in enumerate(cases, start=1):
                account = "admin" if case["permission_profile"] == "full" else "viewer"
                token = tokens[account]
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                session = await client.post(
                    "/session", json={"project_id": project_id}, headers=headers
                )
                session.raise_for_status()
                session_id = session.json()["session_id"]

                problems.clear()
                start = time.perf_counter()
                response = await client.post(
                    "/intent", json={"session_id": session_id, "raw_text": case["text"]}
                )
                client_ms = round((time.perf_counter() - start) * 1000, 2)
                body = response.json() if response.status_code == 200 else None
                log = pipeline_logs.get(session_id)
                record = {
                    "id": case["id"],
                    "text": case["text"],
                    "origin": case.get("origin"),
                    "kind": case_kind(case),
                    "account": account,
                    "expected_capability_id": case["expected_capability_id"],
                    "http_status": response.status_code,
                    "status": body["status"] if body else None,
                    "returned_capability_id": (
                        (body.get("capability") or {}).get("capability_id")
                        if body
                        else None
                    ),
                    "ui_change": body.get("ui_change") if body else None,
                    "error": None if body else response.text[:500],
                    "bucket": classify(case, body),
                    "path": path_taken(log),
                    "client_ms": client_ms,
                    "log": {k: log[k] for k in STAGES if k in log} if log else None,
                    "warnings": list(problems),
                }
                records.append(record)
                print(
                    f"[{index:>2}/{len(cases)}] {case['id']} {record['bucket']:<20} "
                    f"{record['status'] or record['http_status']!s:<9} "
                    f"{record['path']:<17} {client_ms:>8.0f} ms  {case['text']}"
                )
                if delay:
                    await asyncio.sleep(delay)
    return records


def run(
    cases_path: Path,
    out: Path,
    viewer_token: str,
    project_id: int,
    delay: float,
    limit: int | None,
    composite: bool = False,
) -> dict:
    from adaptive_ui_service.app.core.config import get_settings

    if composite:
        cases = load_composite_cases(cases_path)
    else:
        capability_ids = {c.capability_id for c in load_manifest()}
        _profiles, cases = load_cases(cases_path, capability_ids)
    if limit is not None:
        cases = cases[:limit]

    records = asyncio.run(_run_cases(cases, viewer_token, project_id, delay))
    settings = get_settings()
    providers = [settings.gemini_model] + [p.model for p in settings.llm_providers]
    result = {
        "metadata": {
            "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "commit": _git_commit(),
            "corpus": str(cases_path.relative_to(ROOT)),
            "corpus_sha256": _file_sha256(cases_path),
            "project_id": project_id,
            "fast_path_threshold": settings.fast_path_threshold,
            "fast_path_skip_llm": settings.fast_path_skip_llm,
            "slow_path_enabled": settings.slow_path_enabled,
            "llm_models": providers,
            "embedding_model": settings.embedding_model_name,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu": _cpu_model(),
            "memory_gib": _total_memory_gib(),
            "delay_between_cases_s": delay,
        },
        **(
            {"composite": summarize(records)}
            if composite
            else {
                "baseline_18": summarize(
                    [r for r in records if r["origin"] == BASELINE_ORIGIN]
                ),
                "all_cases": summarize(records),
            }
        ),
        "records": records,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--composite",
        action="store_true",
        help="run the composite-view cases (T4.4) instead of the main corpus",
    )
    parser.add_argument("--project-id", type=int, default=1)
    parser.add_argument(
        "--delay", type=float, default=0.0, help="seconds to wait between cases"
    )
    parser.add_argument("--limit", type=int, help="only run the first N cases")
    parser.add_argument(
        "--database-url",
        default=os.environ.get("TEST_DATABASE_URL"),
        help="diff store for the approved cases; defaults to TEST_DATABASE_URL",
    )
    arguments = parser.parse_args(argv)

    if not arguments.database_url:
        parser.error(
            "set --database-url or TEST_DATABASE_URL; approved cases are stored "
            "there, so do not use the demo database"
        )
    # Settings are read when the app is imported, so this must come first.
    os.environ["DATABASE_URL"] = arguments.database_url

    viewer_token = os.environ.get("E2E_VIEWER_TOKEN")
    if not viewer_token:
        parser.error("E2E_VIEWER_TOKEN must be set to the viewer's API token")

    cases = arguments.cases or (
        COMPOSITE_CASES if arguments.composite else DEFAULT_CASES
    )
    out = arguments.out or (COMPOSITE_OUT if arguments.composite else DEFAULT_OUT)
    result = run(
        cases.resolve(),
        out.resolve(),
        viewer_token,
        arguments.project_id,
        arguments.delay,
        arguments.limit,
        composite=arguments.composite,
    )
    summary = {
        key: result[key]
        for key in ("composite", "baseline_18", "all_cases")
        if key in result
    }
    for part in summary.values():
        part.pop("latency_ms_by_path", None)
    print(json.dumps(summary, indent=2))
    print(f"Results written to {out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
