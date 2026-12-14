# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import json
import re
import zlib

import numpy as np
import pytest

import adaptive_ui_service.app.services.retrieval_service as retrieval_service
from adaptive_ui_service.app.core.exceptions import IndexStaleError
from adaptive_ui_service.app.models.capability import Capability


class HashEmbedder:
    def __init__(self, dimension: int = 64) -> None:
        self.dimension = dimension

    def encode(self, texts: list[str]) -> np.ndarray:
        vectors = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in re.findall(r"\w+", text.lower()):
                bucket = zlib.crc32(token.encode("utf-8")) % self.dimension
                vectors[row, bucket] += 1
        return vectors


def _write_manifest(path, capabilities: list[Capability]) -> None:
    path.write_text(
        json.dumps(
            [capability.model_dump(mode="json") for capability in capabilities],
            indent=2,
        ),
        encoding="utf-8",
    )


def test_known_query_returns_expected_capability_in_top_three(
    capabilities: list[Capability], tmp_path
) -> None:
    manifest_path = tmp_path / "manifest.json"
    _write_manifest(manifest_path, capabilities)
    index, _vectors, _metadata = retrieval_service.build_index(
        capabilities,
        HashEmbedder(),
        "test-model",
        manifest_path,
    )
    service = retrieval_service.RetrievalService(index, capabilities, HashEmbedder())

    results = service.retrieve("Please hide the Assignee column")

    assert "column_hide_assignee" in [
        result.capability.capability_id for result in results[:3]
    ]


def test_k_limits_results_and_rejects_non_positive_values(
    capabilities: list[Capability], tmp_path
) -> None:
    manifest_path = tmp_path / "manifest.json"
    _write_manifest(manifest_path, capabilities)
    index, _vectors, _metadata = retrieval_service.build_index(
        capabilities,
        HashEmbedder(),
        "test-model",
        manifest_path,
    )
    service = retrieval_service.RetrievalService(index, capabilities, HashEmbedder())

    assert len(service.retrieve("work-package view", k=2)) == 2
    assert len(service.retrieve("work-package view", k=100)) == len(capabilities)
    with pytest.raises(ValueError, match="k must be at least 1"):
        service.retrieve("work-package view", k=0)


def test_empty_index_returns_no_results() -> None:
    assert retrieval_service.RetrievalService.empty().retrieve("any query") == []


def test_normalization_handles_zero_vectors_without_nan() -> None:
    vectors = retrieval_service.l2_normalize(
        np.array([[0, 0], [3, 4]], dtype=np.float32)
    )

    assert np.isfinite(vectors).all()
    assert vectors[0].tolist() == [0.0, 0.0]
    assert np.linalg.norm(vectors[1]) == pytest.approx(1.0)


def test_artifact_round_trip_preserves_mapping_and_scores(
    capabilities: list[Capability], tmp_path
) -> None:
    manifest_path = tmp_path / "manifest.json"
    index_dir = tmp_path / "index"
    _write_manifest(manifest_path, capabilities)
    embedder = HashEmbedder()
    index, vectors, metadata = retrieval_service.build_index(
        capabilities,
        embedder,
        "test-model",
        manifest_path,
    )
    retrieval_service.save_index(index_dir, index, vectors, metadata)

    service = retrieval_service.RetrievalService.from_artifacts(
        index_dir,
        capabilities,
        model_name="test-model",
        manifest_path=manifest_path,
        embedder=embedder,
    )
    results = service.retrieve(capabilities[0].description)

    assert results[0].capability.capability_id == capabilities[0].capability_id
    assert results[0].score == pytest.approx(1.0, abs=1e-5)
    assert all(left.score >= right.score for left, right in zip(results, results[1:]))


def test_stale_model_name_is_rejected(capabilities: list[Capability], tmp_path) -> None:
    manifest_path = tmp_path / "manifest.json"
    index_dir = tmp_path / "index"
    _write_manifest(manifest_path, capabilities)
    index, vectors, metadata = retrieval_service.build_index(
        capabilities,
        HashEmbedder(),
        "built-model",
        manifest_path,
    )
    retrieval_service.save_index(index_dir, index, vectors, metadata)

    with pytest.raises(IndexStaleError, match="configured model"):
        retrieval_service.RetrievalService.from_artifacts(
            index_dir,
            capabilities,
            model_name="configured-model",
            manifest_path=manifest_path,
            embedder=HashEmbedder(),
        )


def test_stale_manifest_hash_is_rejected(
    capabilities: list[Capability], tmp_path
) -> None:
    manifest_path = tmp_path / "manifest.json"
    index_dir = tmp_path / "index"
    _write_manifest(manifest_path, capabilities)
    index, vectors, metadata = retrieval_service.build_index(
        capabilities,
        HashEmbedder(),
        "test-model",
        manifest_path,
    )
    retrieval_service.save_index(index_dir, index, vectors, metadata)
    manifest_path.write_text("[]", encoding="utf-8")

    with pytest.raises(IndexStaleError, match="different manifest"):
        retrieval_service.RetrievalService.from_artifacts(
            index_dir,
            capabilities,
            model_name="test-model",
            manifest_path=manifest_path,
            embedder=HashEmbedder(),
        )


def test_examples_are_indexed_and_each_capability_appears_once(
    capabilities: list[Capability], tmp_path
) -> None:
    with_examples = [
        (
            capability.model_copy(
                update={"examples": ["get rid of the people column", "no assignees"]}
            )
            if capability.capability_id == "column_hide_assignee"
            else capability
        )
        for capability in capabilities
    ]
    manifest_path = tmp_path / "manifest.json"
    index_dir = tmp_path / "index"
    _write_manifest(manifest_path, with_examples)
    embedder = HashEmbedder()
    index, vectors, metadata = retrieval_service.build_index(
        with_examples,
        embedder,
        "test-model",
        manifest_path,
    )
    retrieval_service.save_index(index_dir, index, vectors, metadata)

    assert metadata.count == len(capabilities) + 2
    assert metadata.capability_ids.count("column_hide_assignee") == 3

    service = retrieval_service.RetrievalService.from_artifacts(
        index_dir,
        with_examples,
        model_name="test-model",
        manifest_path=manifest_path,
        embedder=embedder,
    )
    results = service.retrieve("get rid of the people column", k=100)

    assert results[0].capability.capability_id == "column_hide_assignee"
    assert results[0].score == pytest.approx(1.0, abs=1e-5)
    ids = [result.capability.capability_id for result in results]
    assert len(ids) == len(set(ids)) == len(capabilities)


def test_index_texts_skip_blank_and_duplicate_examples(
    capabilities: list[Capability],
) -> None:
    capability = capabilities[0].model_copy(
        update={"examples": ["hide assignee", " ", capabilities[0].description]}
    )

    assert capability.index_texts() == [capability.description, "hide assignee"]


def test_old_index_schema_is_rejected(capabilities: list[Capability], tmp_path) -> None:
    manifest_path = tmp_path / "manifest.json"
    index_dir = tmp_path / "index"
    _write_manifest(manifest_path, capabilities)
    index, vectors, metadata = retrieval_service.build_index(
        capabilities,
        HashEmbedder(),
        "test-model",
        manifest_path,
    )
    retrieval_service.save_index(
        index_dir, index, vectors, metadata.model_copy(update={"schema_version": 1})
    )

    with pytest.raises(IndexStaleError, match="build_index"):
        retrieval_service.load_index(index_dir)
