from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from adaptive_ui_service.app.models import retrieval
    from adaptive_ui_service.app.services.permissions_service import PermissionSet

ROOT = Path(__file__).resolve().parents[1]

DEFAULT_CASES = (
    ROOT / "adaptive_ui_service" / "tests" / "data" / "fast_path_eval_cases.json"
)
DEFAULT_RESULTS = ROOT / "docs" / "spikes" / "artifacts" / "spike-1-results.json"
THRESHOLDS = (0.75, 0.80, 0.85)
EXPECTED_BUCKETS = (
    "correct_hit",
    "wrong_hit",
    "fallback",
    "permission_filtered",
)


def load_cases(path: Path, capability_ids: set[str]) -> tuple[dict, list[dict]]:
    corpus = json.loads(path.read_text(encoding="utf-8"))
    profiles = corpus.get("permission_profiles")
    cases = corpus.get("cases")
    if not isinstance(profiles, dict) or not isinstance(cases, list):
        raise ValueError("Corpus requires permission_profiles and cases")
    if len(cases) < 48:
        raise ValueError(f"Corpus has {len(cases)} cases; at least 48 are required")

    seen_ids: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("Every corpus case must be an object")
        case_id = case.get("id")
        if not isinstance(case_id, str) or case_id in seen_ids:
            raise ValueError(f"Missing or duplicate case id: {case_id!r}")
        seen_ids.add(case_id)
        if not isinstance(case.get("text"), str) or not case["text"].strip():
            raise ValueError(f"{case_id} must have non-empty text")
        if case.get("permission_profile") not in profiles:
            raise ValueError(f"{case_id} references an unknown permission profile")
        expected_id = case.get("expected_capability_id")
        if expected_id is not None and expected_id not in capability_ids:
            raise ValueError(f"{case_id} references unknown capability {expected_id!r}")
        if case.get("expected_outcome") not in (None, "permission_filtered"):
            raise ValueError(f"{case_id} has an unsupported expected outcome")
        if (
            case.get("expected_outcome") == "permission_filtered"
            and expected_id is None
        ):
            raise ValueError(
                f"{case_id} requires a capability for permission filtering"
            )

    return profiles, cases


def classify_result(
    result: retrieval.FastPathResult,
    case: dict,
    ranked: list[retrieval.ScoredCapability],
    permission_set: PermissionSet,
    threshold: float,
) -> dict[str, Any]:
    from adaptive_ui_service.app.models.retrieval import FastPathStatus
    from adaptive_ui_service.app.services.fast_path_service import is_permitted

    expected_id = case["expected_capability_id"]
    expected_outcome = case.get("expected_outcome")

    if result.status == FastPathStatus.HIT:
        matched = result.capability is not None and (
            result.capability.capability_id == expected_id
        )
        bucket = "correct_hit" if matched and expected_outcome is None else "wrong_hit"
        return {
            "bucket": bucket,
            "expected_pass": bucket == "correct_hit",
            "returned_capability_id": (
                result.capability.capability_id if result.capability else None
            ),
            "score": result.score,
        }

    if result.status == FastPathStatus.PERMISSION_FILTERED:
        top_candidate = ranked[0] if ranked else None
        expected_candidate_blocked = (
            expected_outcome == "permission_filtered"
            and top_candidate is not None
            and top_candidate.capability.capability_id == expected_id
            and top_candidate.score >= threshold
            and not is_permitted(
                top_candidate.capability,
                frozenset(permission_set.permissions),
            )
        )
        return {
            "bucket": "permission_filtered",
            "expected_pass": expected_candidate_blocked,
            "returned_capability_id": None,
            "score": None,
        }

    return {
        "bucket": "fallback",
        "expected_pass": expected_id is None and expected_outcome is None,
        "returned_capability_id": (
            result.capability.capability_id if result.capability else None
        ),
        "score": result.score,
    }


def rate(numerator: int, denominator: int) -> dict[str, int | float | None]:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": numerator / denominator if denominator else None,
    }


def aggregate_metrics(classifications: list[dict], cases: list[dict]) -> dict:
    counts = Counter(item["bucket"] for item in classifications)
    positive_permitted = sum(
        case["expected_capability_id"] is not None
        and case.get("expected_outcome") != "permission_filtered"
        for case in cases
    )
    expected_permission_cases = sum(
        case.get("expected_outcome") == "permission_filtered" for case in cases
    )
    hits = counts["correct_hit"] + counts["wrong_hit"]
    total = len(cases)

    return {
        "case_count": total,
        "counts": {bucket: counts[bucket] for bucket in EXPECTED_BUCKETS},
        "expected_permission_filtered_passes": sum(
            item["expected_pass"]
            for item, case in zip(classifications, cases, strict=True)
            if case.get("expected_outcome") == "permission_filtered"
        ),
        "expected_permission_filtered_cases": expected_permission_cases,
        "rates": {
            "correct_hit_rate": rate(counts["correct_hit"], positive_permitted),
            "wrong_hit_rate": rate(counts["wrong_hit"], total),
            "fallback_rate": rate(counts["fallback"], total),
            "permission_filtered_rate": rate(counts["permission_filtered"], total),
            "precision": rate(counts["correct_hit"], hits),
        },
        "expected_pass_count": sum(item["expected_pass"] for item in classifications),
    }


def _permission_set(case: dict, profiles: dict) -> PermissionSet:
    from adaptive_ui_service.app.services.permissions_service import PermissionSet

    return PermissionSet(
        user_id=0,
        project_id=0,
        permissions=profiles[case["permission_profile"]],
    )


def _summarize_latency(samples: list[float]) -> dict[str, float]:
    return {
        "min_ms": min(samples),
        "p50_ms": float(np.percentile(samples, 50)),
        "p95_ms": float(np.percentile(samples, 95)),
        "max_ms": max(samples),
    }


def _failing_cases(cases: list[dict], records: list[dict]) -> list[dict]:
    failures = []
    for case, record in zip(cases, records, strict=True):
        if not record["expected_pass"]:
            failures.append(
                {
                    "id": case["id"],
                    "text": case["text"],
                    "expected_capability_id": case["expected_capability_id"],
                    "returned_capability_id": record["returned_capability_id"],
                    "score": record["score"],
                    "bucket": record["bucket"],
                }
            )
    return failures


def _cpu_model() -> str | None:
    processor = platform.processor()
    if processor:
        return processor
    cpu_info = Path("/proc/cpuinfo")
    if cpu_info.is_file():
        for line in cpu_info.read_text(encoding="utf-8").splitlines():
            if line.lower().startswith("model name"):
                return line.partition(":")[2].strip()
    return None


def _total_memory_gib() -> float | None:
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        page_count = os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return None
    return round(page_size * page_count / 1024**3, 2)


def _git_commit() -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _display_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path.resolve())


def _recommend_threshold(metrics: dict[str, dict]) -> str:
    eligible = [
        threshold
        for threshold, summary in metrics.items()
        if summary["rates"]["wrong_hit_rate"]["numerator"] <= 1
    ]
    if not eligible:
        return "0.85"
    return min(
        eligible,
        key=lambda threshold: (
            -metrics[threshold]["rates"]["correct_hit_rate"]["value"],
            float(threshold),
        ),
    )


def run_benchmark(
    cases_path: Path,
    results_path: Path,
    *,
    repeats: int = 20,
    warmup_count: int = 5,
) -> dict:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    from adaptive_ui_service.app.core.config import Settings, settings
    from adaptive_ui_service.app.models.capability import load_manifest
    from adaptive_ui_service.app.services import retrieval_service
    from adaptive_ui_service.app.services.fast_path_service import FastPathService

    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    if warmup_count < 1:
        raise ValueError("warmup_count must be at least 1")

    capabilities = load_manifest()
    profiles, cases = load_cases(
        cases_path,
        {capability.capability_id for capability in capabilities},
    )

    model_start = time.perf_counter()
    embedder = retrieval_service.SentenceTransformerEmbedder(
        settings.embedding_model_name
    )
    model_load_ms = (time.perf_counter() - model_start) * 1000

    index_start = time.perf_counter()
    retriever = retrieval_service.RetrievalService.from_artifacts(
        settings.index_dir,
        capabilities,
        model_name=settings.embedding_model_name,
        embedder=embedder,
    )
    index_load_ms = (time.perf_counter() - index_start) * 1000
    index_metadata = retrieval_service.IndexMeta.model_validate_json(
        (settings.index_dir / "meta.json").read_text(encoding="utf-8")
    )
    fast_path = FastPathService(
        retriever=retriever,
        threshold=settings.fast_path_threshold,
        candidate_k=settings.fast_path_candidate_k,
    )

    cold_start = time.perf_counter()
    cold_ranked = retriever.retrieve(
        cases[0]["text"],
        k=settings.fast_path_candidate_k,
    )
    cold_latency_ms = (time.perf_counter() - cold_start) * 1000

    for case in cases[:warmup_count]:
        retriever.retrieve(case["text"], k=settings.fast_path_candidate_k)

    candidate_lists: list[list[retrieval.ScoredCapability]] = []
    latency_samples: list[float] = []
    case_latency_samples: list[list[float]] = []
    for case_index, case in enumerate(cases):
        per_case_samples = []
        ranked_candidates: list[retrieval.ScoredCapability] | None = (
            cold_ranked if case_index == 0 else None
        )
        for _ in range(repeats):
            started = time.perf_counter()
            ranked = retriever.retrieve(
                case["text"],
                k=settings.fast_path_candidate_k,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000
            per_case_samples.append(elapsed_ms)
            latency_samples.append(elapsed_ms)
            if ranked_candidates is None:
                ranked_candidates = ranked
        candidate_lists.append(ranked_candidates or [])
        case_latency_samples.append(per_case_samples)

    per_threshold: dict[str, dict] = {}
    case_results: dict[str, list[dict]] = {}
    for threshold in THRESHOLDS:
        key = f"{threshold:.2f}"
        records = []
        classifications = []
        for case, ranked in zip(cases, candidate_lists, strict=True):
            permission_set = _permission_set(case, profiles)
            result = fast_path.decide_candidates(
                ranked,
                permission_set,
                threshold=threshold,
            )
            classification = classify_result(
                result,
                case,
                ranked,
                permission_set,
                threshold,
            )
            classifications.append(classification)
            records.append(
                {
                    "id": case["id"],
                    "bucket": classification["bucket"],
                    "expected_pass": classification["expected_pass"],
                    "returned_capability_id": classification["returned_capability_id"],
                    "score": classification["score"],
                }
            )
        per_threshold[key] = aggregate_metrics(classifications, cases)
        per_threshold[key]["failing_cases"] = _failing_cases(cases, records)
        case_results[key] = records

    fine_sweep = []
    for threshold_step in range(60, 96):
        threshold = threshold_step / 100
        classifications = []
        for case, ranked in zip(cases, candidate_lists, strict=True):
            permission_set = _permission_set(case, profiles)
            result = fast_path.decide_candidates(
                ranked,
                permission_set,
                threshold=threshold,
            )
            classifications.append(
                classify_result(result, case, ranked, permission_set, threshold)
            )
        summary = aggregate_metrics(classifications, cases)
        fine_sweep.append(
            {
                "threshold": f"{threshold:.2f}",
                "correct_hit_rate": summary["rates"]["correct_hit_rate"],
                "wrong_hit_rate": summary["rates"]["wrong_hit_rate"],
                "fallback_rate": summary["rates"]["fallback_rate"],
            }
        )

    threshold_080_records = case_results["0.80"]
    correct_hit_scores = [
        record["score"]
        for record in threshold_080_records
        if record["bucket"] == "correct_hit" and record["score"] is not None
    ]
    negative_top_scores = [
        ranked[0].score
        for case, ranked in zip(cases, candidate_lists, strict=True)
        if case["expected_capability_id"] is None and ranked
    ]

    baseline_indices = [
        index
        for index, case in enumerate(cases)
        if case["origin"] == "authored_baseline_18"
    ]
    baseline_metrics = {}
    for threshold in THRESHOLDS:
        baseline_classifications = []
        for index in baseline_indices:
            case = cases[index]
            ranked = candidate_lists[index]
            permission_set = _permission_set(case, profiles)
            result = fast_path.decide_candidates(
                ranked,
                permission_set,
                threshold=threshold,
            )
            baseline_classifications.append(
                classify_result(result, case, ranked, permission_set, threshold)
            )
        baseline_metrics[f"{threshold:.2f}"] = aggregate_metrics(
            baseline_classifications,
            [cases[index] for index in baseline_indices],
        )

    device = str(getattr(getattr(embedder, "_model", None), "device", "unknown"))
    result_data = {
        "metadata": {
            "git_commit": _git_commit(),
            "git_worktree_dirty": bool(
                subprocess.run(
                    ["git", "status", "--porcelain"],
                    cwd=ROOT,
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
            ),
            "source_sha256": {
                "benchmark_script": _file_sha256(
                    ROOT / "scripts" / "benchmark_fast_path.py"
                ),
                "fast_path_service": _file_sha256(
                    ROOT
                    / "adaptive_ui_service"
                    / "app"
                    / "services"
                    / "fast_path_service.py"
                ),
                "config": _file_sha256(
                    ROOT / "adaptive_ui_service" / "app" / "core" / "config.py"
                ),
                "evaluation_corpus": _file_sha256(cases_path),
            },
            "embedding_model": settings.embedding_model_name,
            "code_default_fast_path_threshold": (
                Settings.model_fields["fast_path_threshold"].default
            ),
            "runtime_configured_fast_path_threshold": settings.fast_path_threshold,
            "manifest_capability_count": len(capabilities),
            "faiss_index_size": index_metadata.count,
            "faiss_vector_dimension": index_metadata.dimension,
            "candidate_k": settings.fast_path_candidate_k,
            "python_version": sys.version,
            "platform": platform.platform(),
            "cpu_model": _cpu_model(),
            "ram_gib": _total_memory_gib(),
            "device": device,
            "gpu_used": device.startswith("cuda"),
            "model_load_ms": model_load_ms,
            "index_load_ms": index_load_ms,
            "cold_first_query_ms": cold_latency_ms,
            "warmup_queries_discarded": warmup_count,
            "timed_repeats_per_case": repeats,
            "latency_sample_count": len(latency_samples),
            "latency": _summarize_latency(latency_samples),
            "latency_labels": {
                "P1_assumption": "cold_first_query_ms",
                "Pmax_assumption": "max_ms",
                "note": (
                    "The sprint document does not define P1 or Pmax; "
                    "confirm this mapping."
                ),
            },
        },
        "corpus": {
            "path": _display_path(cases_path),
            "case_count": len(cases),
            "origin_counts": dict(Counter(case["origin"] for case in cases)),
            "category_counts": dict(Counter(case["category"] for case in cases)),
            "permission_profile_counts": dict(
                Counter(case["permission_profile"] for case in cases)
            ),
            "raw_inputs_only": True,
            "normalized_inputs_run": False,
        },
        "threshold_metrics": per_threshold,
        "recommended_threshold_by_preregistered_rule": _recommend_threshold(
            per_threshold
        ),
        "authored_baseline_18_metrics": baseline_metrics,
        "case_outcomes": case_results,
        "fine_sweep": fine_sweep,
        "score_separation_at_0_80": {
            "mean_correct_hit_score": (
                statistics.mean(correct_hit_scores) if correct_hit_scores else None
            ),
            "correct_hit_count": len(correct_hit_scores),
            "mean_negative_top1_score": (
                statistics.mean(negative_top_scores) if negative_top_scores else None
            ),
            "negative_case_count": len(negative_top_scores),
        },
        "cases": [
            {
                **case,
                "retrieved_candidates": [
                    {
                        "capability_id": candidate.capability.capability_id,
                        "score": candidate.score,
                    }
                    for candidate in ranked
                ],
                "latency_samples_ms": samples,
            }
            for case, ranked, samples in zip(
                cases,
                candidate_lists,
                case_latency_samples,
                strict=True,
            )
        ],
    }
    results_path.parent.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(result_data, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return result_data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark fast-path retrieval and threshold outcomes"
    )
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--out", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument("--warmup", type=int, default=5)
    arguments = parser.parse_args(argv)

    result = run_benchmark(
        arguments.cases.resolve(),
        arguments.out.resolve(),
        repeats=arguments.repeats,
        warmup_count=arguments.warmup,
    )
    print(f"Results written to {arguments.out.resolve()}")
    print(
        json.dumps(
            {
                threshold: {
                    "counts": summary["counts"],
                    "rates": summary["rates"],
                    "expected_permission_filtered_passes": (
                        f'{summary["expected_permission_filtered_passes"]}/'
                        f'{summary["expected_permission_filtered_cases"]}'
                    ),
                }
                for threshold, summary in result["threshold_metrics"].items()
            },
            indent=2,
        )
    )
    print(json.dumps(result["metadata"]["latency"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
