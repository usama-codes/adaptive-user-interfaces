# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Check that normalization tells new components from changes to existing UI (T6.6).

Every request is sent to the real language model, and nothing is stored. The
generation corpus must come back as ``create_component`` with the right page; the
pipeline and composite corpora and the corpus's ``change_requests`` must not.
Each request is normalized even when the pipeline would answer it without the
model; ``skips_normalization`` says so. See ``docs/evaluation/README.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from adaptive_ui_service.app.models.component_spec import (
    ACTIONS,
    BLOCKS,
    PAGES,
    SOURCES,
)
from scripts.benchmark_fast_path import (
    DEFAULT_CASES,
    ROOT,
    _file_sha256,
    _git_commit,
    rate,
)
from scripts.benchmark_pipeline import COMPOSITE_CASES

GENERATION_CASES = ROOT / "docs" / "evaluation" / "generation_cases.json"
DEFAULT_OUT = ROOT / "docs" / "evaluation" / "normalization-results.json"
CREATE_COMPONENT = "create_component"


def load_generation_cases(path: Path = GENERATION_CASES) -> dict[str, Any]:
    corpus = json.loads(path.read_text(encoding="utf-8"))
    profiles = corpus["permission_profiles"]
    seen: set[str] = set()
    for case in corpus["cases"] + corpus["change_requests"]:
        case_id = case["id"]
        if case_id in seen:
            raise ValueError(f"Duplicate case id: {case_id}")
        seen.add(case_id)
        if not case["text"].strip():
            raise ValueError(f"{case_id} must have non-empty text")
        if case["current_page"] not in PAGES:
            raise ValueError(f"{case_id} has an unknown current page")
    for case in corpus["cases"]:
        case_id = case["id"]
        if case["page"] not in PAGES:
            raise ValueError(f"{case_id} has an unknown page")
        source = SOURCES.get(case["source"])
        if source is None or case["block"] not in BLOCKS:
            raise ValueError(f"{case_id} has an unknown source or block")
        if case["block"] not in source.blocks:
            raise ValueError(f"{case_id}: {case['source']} has no {case['block']}")
        if not set(case.get("fields", [])) <= set(source.fields):
            raise ValueError(f"{case_id} has an unknown field")
        if any(
            case["block"] not in ACTIONS[name].controls
            for name in case.get("actions", [])
        ):
            raise ValueError(f"{case_id}: a {case['block']} can't carry its actions")
        if case["permission_profile"] not in profiles:
            raise ValueError(f"{case_id} has an unknown permission profile")
    return corpus


def load_requests() -> list[dict]:
    corpus = load_generation_cases()

    def existing(path: Path) -> list[dict]:
        return json.loads(path.read_text(encoding="utf-8"))["cases"]

    groups = {
        "generation": corpus["cases"],
        "change_requests": corpus["change_requests"],
        "pipeline": existing(DEFAULT_CASES),
        "composite": existing(COMPOSITE_CASES),
    }
    return [
        {
            "id": case["id"],
            "group": group,
            "text": case["text"],
            "current_page": case.get("current_page"),
            "expected_page": case.get("page"),
            "expected_actions": case.get("actions", []),
        }
        for group, cases in groups.items()
        for case in cases
    ]


def classify(request: dict, intent: dict | None) -> str:
    """``misrouted`` is a change to existing UI taken for a new component; it
    must never happen."""
    if intent is None:
        return "error"
    created = intent["action"] == CREATE_COMPONENT
    if request["group"] != "generation":
        return "misrouted" if created else "correct"
    if not created:
        return "missed"
    if intent.get("page") != request["expected_page"]:
        return "wrong_page"
    if set(intent.get("actions", [])) != set(request["expected_actions"]):
        return "wrong_actions"
    return "correct"


def summarize(records: list[dict]) -> dict[str, dict]:
    summary = {}
    for group in dict.fromkeys(record["group"] for record in records):
        rows = [record for record in records if record["group"] == group]
        counts = Counter(record["bucket"] for record in rows)
        summary[group] = {
            "accuracy": rate(counts["correct"], len(rows)),
            "counts": dict(sorted(counts.items())),
            "skips_normalization": sum(
                record["skips_normalization"] is not None for record in rows
            ),
        }
    return summary


def _skip_reason(text: str, fast_path: Any) -> str | None:
    """Why the pipeline would answer this request before normalizing it."""
    from adaptive_ui_service.app.services import governance_service, router

    if router.names_several_changes(text):
        return "several_changes"
    candidates, _rejection = governance_service.screen_candidates(
        fast_path.retrieve_candidates(text), {1}
    )
    match = fast_path.direct_match(candidates)
    return f"direct_match:{match.capability.capability_id}" if match else None


async def _run(requests: list[dict], delay: float, attempts: int) -> list[dict]:
    from adaptive_ui_service.app.core.config import get_settings
    from adaptive_ui_service.app.core.exceptions import APIError
    from adaptive_ui_service.app.models.capability import load_manifest
    from adaptive_ui_service.app.routes.intent import _build_user_context
    from adaptive_ui_service.app.services import (
        llm_providers,
        normalization_service,
        retrieval_service,
    )
    from adaptive_ui_service.app.services.fast_path_service import FastPathService

    settings = get_settings()
    capabilities = load_manifest()
    fast_path = FastPathService.from_settings(
        retrieval_service.RetrievalService.from_artifacts(
            settings.index_dir,
            capabilities,
            model_name=settings.embedding_model_name,
            embedder=retrieval_service.SentenceTransformerEmbedder(
                settings.embedding_model_name
            ),
        ),
        settings,
    )
    context = _build_user_context(capabilities)

    records = []
    for index, request in enumerate(requests, start=1):
        intent, error = None, None
        for _attempt in range(attempts):
            llm_providers.start_request(settings)
            try:
                intent = await normalization_service.normalize_intent(
                    request["text"], context, request["current_page"]
                )
                error = None
                break
            except llm_providers.LlmUnavailableError as unavailable:
                error = str(unavailable)
                await asyncio.sleep(max(delay, 15))
            except APIError as failed:
                error = type(failed).__name__
                break
        record = {
            **request,
            "intent": intent,
            "error": error,
            "bucket": classify(request, intent),
            "skips_normalization": _skip_reason(request["text"], fast_path),
        }
        records.append(record)
        print(
            f"[{index:>3}/{len(requests)}] {request['id']} {record['bucket']:<10} "
            f"{(intent or {}).get('action', error)!s:<17} {request['text']}",
            flush=True,
        )
        await asyncio.sleep(delay)
    return records


def main(argv: list[str] | None = None) -> int:
    from adaptive_ui_service.app.core.config import get_settings

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--delay", type=float, default=4.0, help="seconds to wait between requests"
    )
    parser.add_argument(
        "--attempts", type=int, default=3, help="tries when no provider answers"
    )
    parser.add_argument(
        "--ids", nargs="+", help="only run these cases, for example N-01 X-05"
    )
    arguments = parser.parse_args(argv)

    requests = load_requests()
    if arguments.ids:
        requests = [r for r in requests if r["id"] in arguments.ids]
    records = asyncio.run(_run(requests, arguments.delay, arguments.attempts))
    settings = get_settings()
    result = {
        "metadata": {
            "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "commit": _git_commit(),
            "corpus": str(GENERATION_CASES.relative_to(ROOT)),
            "corpus_sha256": _file_sha256(GENERATION_CASES),
            "llm_models": [settings.gemini_model]
            + [provider.model for provider in settings.llm_providers],
            "delay_between_requests_s": arguments.delay,
        },
        "summary": summarize(records),
        "records": records,
    }
    arguments.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))
    return 0 if all(r["bucket"] == "correct" for r in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
