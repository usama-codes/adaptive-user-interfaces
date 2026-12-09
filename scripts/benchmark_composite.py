"""Run the composite corpus through the full /intent pipeline and score it (T4.4).

Each case asks for several changes at once. It is right when one composite is
stored that makes every expected change; see ``classify_composite``. Like
``benchmark_pipeline``, it needs the running stack and a separate diff store.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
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
from scripts.benchmark_pipeline import _run_cases, change_effects, summarize

DEFAULT_CASES = (
    ROOT / "adaptive_ui_service" / "tests" / "data" / "composite_eval_cases.json"
)
DEFAULT_OUT = ROOT / "docs" / "evaluation" / "composite-results.json"


def load_composite_cases(path: Path, ui_changes: dict[str, dict]) -> list[dict]:
    corpus = json.loads(path.read_text(encoding="utf-8"))
    cases = corpus["cases"]
    seen: set[str] = set()
    for case in cases:
        if case["id"] in seen:
            raise ValueError(f"Duplicate case id {case['id']!r}")
        seen.add(case["id"])
        if case.get("permission_profile") not in corpus["permission_profiles"]:
            raise ValueError(f"{case['id']} references an unknown permission profile")
        steps = case.get("expected_steps")
        if not isinstance(steps, list) or len(steps) < 2:
            raise ValueError(f"{case['id']} needs at least two expected_steps")
        unknown = [step for step in steps if step not in ui_changes]
        if unknown:
            raise ValueError(f"{case['id']} references unknown capabilities {unknown}")
        case["_expected_effects"] = sorted(
            set().union(*(change_effects(ui_changes[step]) for step in steps))
        )
    return cases


def composite_summary(records: list[dict]) -> dict[str, Any]:
    counts = Counter(record["bucket"] for record in records)
    composed = [r for r in records if r["steps_stored"]]
    return {
        **summarize(records),
        "composed_correctly": f"{counts['correct']}/{len(records)}",
        "composed_rate": rate(counts["correct"], len(records)),
        "flagged_as_several_changes": sum(
            r["flagged_as_several_changes"] for r in records
        ),
        "mean_steps_stored": (
            round(statistics.fmean(r["steps_stored"] for r in composed), 2)
            if composed
            else None
        ),
        "latency_ms_composites": _summarize_latency(
            [r["client_ms"] for r in composed if r["client_ms"] is not None]
        )
        if composed
        else None,
        "demo_cases": {r["id"]: r["bucket"] for r in records if r.get("demo")},
    }


def run(cases_path: Path, out: Path, project_id: int, delay: float) -> dict:
    from adaptive_ui_service.app.core.config import get_settings
    from adaptive_ui_service.app.models.capability import load_manifest

    ui_changes = {c.capability_id: c.ui_change for c in load_manifest()}
    cases = load_composite_cases(cases_path, ui_changes)
    records = asyncio.run(
        _run_cases(cases, viewer_token="", project_id=project_id, delay=delay)
    )
    for record, case in zip(records, cases, strict=True):
        record["demo"] = bool(case.get("demo"))

    settings = get_settings()
    result = {
        "metadata": {
            "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "commit": _git_commit(),
            "corpus": str(cases_path.relative_to(ROOT)),
            "corpus_sha256": _file_sha256(cases_path),
            "project_id": project_id,
            "fast_path_threshold": settings.fast_path_threshold,
            "slow_path_enabled": settings.slow_path_enabled,
            "llm_models": [settings.gemini_model]
            + [provider.model for provider in settings.llm_providers],
            "python": platform.python_version(),
            "platform": platform.platform(),
            "delay_between_cases_s": delay,
        },
        "summary": composite_summary(records),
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
    parser.add_argument("--delay", type=float, default=0.0)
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
    os.environ["DATABASE_URL"] = arguments.database_url

    result = run(
        arguments.cases.resolve(),
        arguments.out.resolve(),
        arguments.project_id,
        arguments.delay,
    )
    summary = dict(result["summary"])
    summary.pop("latency_ms_by_path", None)
    print(json.dumps(summary, indent=2))
    print(f"Results written to {arguments.out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
