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
from pathlib import Path
from typing import Any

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
BASELINE_ORIGIN = "authored_baseline_18"
STAGES = (
    "normalize_ms",
    "governance_ms",
    "composite_check_ms",
    "permissions_ms",
    "route_ms",
    "slow_path_ms",
    "store_ms",
    "total_ms",
)


def change_effects(ui_change: dict | None) -> set[str]:
    """What a change does, one entry per filter, sort, grouping, column, widget
    or view, so a composite is compared by effect rather than by how its steps
    are split."""
    if not ui_change:
        return set()
    steps = ui_change.get("steps") if ui_change.get("action") == "composite" else None
    effects: set[str] = set()
    for step in steps or [ui_change]:
        action, target, value = (
            step.get("action"),
            step.get("target"),
            step.get("value"),
        )
        if action == "set_query" and isinstance(value, dict):
            for item in value.get("filters") or []:
                values = ",".join(item.get("values") or [])
                effects.add(
                    f"filter:{item.get('field')}:{item.get('operator')}:{values}"
                )
            effects.update(
                f"remove_filter:{field}" for field in value.get("remove_filters") or []
            )
            if value.get("sort_by"):
                sort = value["sort_by"]
                effects.add(f"sort:{sort.get('field')}:{sort.get('direction')}")
            if "group_by" in value:
                effects.add(f"group:{value['group_by']}")
        elif action == "move_widget":
            effects.add(f"move:{target}")
        elif action == "select_view":
            effects.add(f"view:{value}")
        else:
            effects.add(f"{action}:{target}:{value}")
    return effects


def classify_composite(case: dict, response: dict) -> str:
    """``correct``: a composite that makes every expected change. ``partial``: an
    approved change that makes only some of them."""
    if response["status"] != "ok":
        return {"fallback": "missed", "rejected": "rejected"}.get(
            response["status"], "error"
        )
    returned = change_effects(response.get("ui_change"))
    expected = set(case["_expected_effects"])
    is_composite = (response.get("ui_change") or {}).get("action") == "composite"
    if is_composite and expected <= returned:
        return "correct"
    return "partial" if expected & returned else "wrong_change"


def composite_detail(case: dict, body: dict | None, log: dict | None) -> dict:
    ui_change = (body or {}).get("ui_change")
    returned = change_effects(ui_change)
    expected = set(case["_expected_effects"])
    return {
        "expected_steps": case["expected_steps"],
        "flagged_as_several_changes": bool(log and log.get("several_changes")),
        "steps_stored": len((ui_change or {}).get("steps") or []) if ui_change else 0,
        "missing_effects": sorted(expected - returned),
        "extra_effects": sorted(returned - expected),
        "message": (body or {}).get("message"),
        "description": ((body or {}).get("capability") or {}).get("description"),
    }


def case_kind(case: dict) -> str:
    if case.get("expected_steps"):
        return "composite"
    if case.get("expected_outcome") == "permission_filtered":
        return "restricted"
    if case["expected_capability_id"] is None:
        return "out_of_scope"
    return "positive"


def classify(case: dict, response: dict | None) -> str:
    """Return the outcome bucket for one case.

    ``correct`` means the pipeline did the right thing: the expected change for a
    positive case, no change for an out-of-scope case, and a rejection for a
    restricted case. ``permission_violation`` is a restricted capability that was
    approved; it must never happen.
    """
    if response is None:
        return "error"
    kind = case_kind(case)
    if kind == "composite":
        return classify_composite(case, response)
    status = response["status"]
    capability_id = (response.get("capability") or {}).get("capability_id")
    expected = case["expected_capability_id"]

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
                    "expected_capability_id": case.get("expected_capability_id"),
                    "http_status": response.status_code,
                    "status": body["status"] if body else None,
                    "returned_capability_id": (
                        (body.get("capability") or {}).get("capability_id")
                        if body
                        else None
                    ),
                    "error": None if body else response.text[:500],
                    "bucket": classify(case, body),
                    "path": path_taken(log),
                    "client_ms": client_ms,
                    "log": {k: log[k] for k in STAGES if k in log} if log else None,
                    "warnings": list(problems),
                }
                if record["kind"] == "composite":
                    record.update(composite_detail(case, body, log))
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
) -> dict:
    from adaptive_ui_service.app.core.config import get_settings
    from adaptive_ui_service.app.models.capability import load_manifest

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
        "baseline_18": summarize(
            [r for r in records if r["origin"] == BASELINE_ORIGIN]
        ),
        "all_cases": summarize(records),
        "records": records,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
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

    result = run(
        arguments.cases.resolve(),
        arguments.out.resolve(),
        viewer_token,
        arguments.project_id,
        arguments.delay,
        arguments.limit,
    )
    summary = {key: result[key] for key in ("baseline_18", "all_cases")}
    for part in summary.values():
        part.pop("latency_ms_by_path", None)
    print(json.dumps(summary, indent=2))
    print(f"Results written to {arguments.out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
