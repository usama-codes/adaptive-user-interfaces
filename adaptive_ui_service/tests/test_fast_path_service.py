# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from collections.abc import Sequence

import pytest
from pydantic import ValidationError

from adaptive_ui_service.app.core.config import Settings
from adaptive_ui_service.app.models import retrieval as retrieval_models
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.app.services.permissions_service import PermissionSet


class StubRetriever:
    def __init__(self, results: Sequence[retrieval_models.ScoredCapability]) -> None:
        self.results = list(results)
        self.calls: list[tuple[str, int]] = []

    def retrieve(
        self, query: str, k: int = 5
    ) -> list[retrieval_models.ScoredCapability]:
        self.calls.append((query, k))
        return self.results[:k]


def _scored(
    capability: Capability,
    score: float,
    *,
    required_permissions: list[str] | None = None,
) -> retrieval_models.ScoredCapability:
    if required_permissions is not None:
        capability = capability.model_copy(
            update={"required_permissions": required_permissions}
        )
    return retrieval_models.ScoredCapability(capability=capability, score=score)


def _permissions(*permissions: str) -> PermissionSet:
    return PermissionSet(user_id=14, project_id=5, permissions=list(permissions))


def _settings_without_env_file(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    return Settings()


def _service(
    results: Sequence[retrieval_models.ScoredCapability],
    *,
    threshold: float = 0.80,
    candidate_k: int = 10,
) -> tuple[FastPathService, StubRetriever]:
    retriever = StubRetriever(results)
    return (
        FastPathService(
            retriever=retriever,
            threshold=threshold,
            candidate_k=candidate_k,
        ),
        retriever,
    )


def test_permitted_candidate_above_threshold_is_a_hit(
    capabilities: list[Capability],
) -> None:
    candidate = _scored(capabilities[0], 0.91)
    service, _ = _service([candidate])

    result = service.fast_path_lookup(
        "hide the assignee column",
        _permissions("view_work_packages"),
    )

    assert result.status == retrieval_models.FastPathStatus.HIT
    assert result.capability == candidate.capability
    assert result.score == 0.91


def test_permitted_candidate_below_threshold_is_low_confidence(
    capabilities: list[Capability],
) -> None:
    candidate = _scored(capabilities[0], 0.62)
    service, _ = _service([candidate])

    result = service.fast_path_lookup(
        "hide the assignee column",
        _permissions("view_work_packages"),
    )

    assert result.status == retrieval_models.FastPathStatus.LOW_CONFIDENCE
    assert result.capability == candidate.capability
    assert result.score == 0.62


def test_confident_candidates_filtered_by_permissions_are_not_exposed(
    capabilities: list[Capability],
) -> None:
    candidates = [
        _scored(capabilities[0], 0.90),
        _scored(capabilities[1], 0.85),
    ]
    service, _ = _service(candidates)

    result = service.fast_path_lookup("change work-package columns", _permissions())

    assert result.status == retrieval_models.FastPathStatus.PERMISSION_FILTERED
    assert result.capability is None
    assert result.score is None


@pytest.mark.parametrize(
    ("threshold", "score", "expected_status"),
    [
        ("0.5", 0.62, retrieval_models.FastPathStatus.HIT),
        ("0.95", 0.91, retrieval_models.FastPathStatus.LOW_CONFIDENCE),
    ],
)
def test_threshold_is_read_from_environment(
    monkeypatch: pytest.MonkeyPatch,
    capabilities: list[Capability],
    threshold: str,
    score: float,
    expected_status: retrieval_models.FastPathStatus,
) -> None:
    monkeypatch.setenv("FAST_PATH_THRESHOLD", threshold)
    settings = _settings_without_env_file(monkeypatch)
    retriever = StubRetriever([_scored(capabilities[0], score)])
    service = FastPathService.from_settings(retriever, settings)

    result = service.fast_path_lookup(
        "hide the assignee column",
        _permissions("view_work_packages"),
    )

    assert result.status == expected_status


def test_forbidden_top_candidate_does_not_hide_permitted_lower_candidate(
    capabilities: list[Capability],
) -> None:
    forbidden = _scored(
        capabilities[0],
        0.92,
        required_permissions=["manage_members"],
    )
    permitted = _scored(capabilities[1], 0.84)
    service, _ = _service([permitted, forbidden])

    result = service.fast_path_lookup(
        "change work-package columns",
        _permissions("view_work_packages"),
    )

    assert result.status == retrieval_models.FastPathStatus.HIT
    assert result.capability == permitted.capability
    assert result.score == 0.84


def test_forbidden_confident_candidate_and_permitted_low_candidate_are_filtered(
    capabilities: list[Capability],
) -> None:
    forbidden = _scored(
        capabilities[0],
        0.92,
        required_permissions=["manage_members"],
    )
    permitted = _scored(capabilities[1], 0.55)
    service, _ = _service([forbidden, permitted])

    result = service.fast_path_lookup(
        "change work-package columns",
        _permissions("view_work_packages"),
    )

    assert result.status == retrieval_models.FastPathStatus.PERMISSION_FILTERED
    assert result.capability is None
    assert result.score is None


def test_low_scoring_forbidden_candidates_are_low_confidence(
    capabilities: list[Capability],
) -> None:
    candidates = [
        _scored(capabilities[0], 0.75, required_permissions=["manage_members"]),
        _scored(capabilities[1], 0.70, required_permissions=["manage_members"]),
    ]
    service, _ = _service(candidates)

    result = service.fast_path_lookup("change work-package columns", _permissions())

    assert result.status == retrieval_models.FastPathStatus.LOW_CONFIDENCE
    assert result.capability is None
    assert result.score is None


def test_score_equal_to_threshold_is_a_hit(capabilities: list[Capability]) -> None:
    candidate = _scored(capabilities[0], 0.80)
    service, _ = _service([candidate], threshold=0.80)

    result = service.fast_path_lookup(
        "hide the assignee column",
        _permissions("view_work_packages"),
    )

    assert result.status == retrieval_models.FastPathStatus.HIT


def test_empty_retrieval_is_low_confidence() -> None:
    service, _ = _service([])

    result = service.fast_path_lookup("unmatched request", _permissions())

    assert result.status == retrieval_models.FastPathStatus.LOW_CONFIDENCE
    assert result.capability is None
    assert result.score is None


def test_empty_permission_set_allows_only_public_capabilities(
    capabilities: list[Capability],
) -> None:
    public_candidate = _scored(
        capabilities[0],
        0.91,
        required_permissions=[],
    )
    restricted_candidate = _scored(capabilities[1], 0.89)
    service, _ = _service([restricted_candidate, public_candidate])

    result = service.fast_path_lookup("change work-package columns", _permissions())

    assert result.status == retrieval_models.FastPathStatus.HIT
    assert result.capability == public_candidate.capability


def test_blank_intent_does_not_call_retriever() -> None:
    service, retriever = _service([])

    result = service.fast_path_lookup("  \n ", _permissions())

    assert result.status == retrieval_models.FastPathStatus.LOW_CONFIDENCE
    assert retriever.calls == []


def test_candidate_depth_and_stripped_query_are_passed_to_retriever() -> None:
    service, retriever = _service([], candidate_k=7)

    service.fast_path_lookup("  hide column  ", _permissions())

    assert retriever.calls == [("hide column", 7)]


def test_threshold_defaults_when_environment_variable_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("FAST_PATH_THRESHOLD", raising=False)
    monkeypatch.delenv("FAST_PATH_CANDIDATE_K", raising=False)

    settings = _settings_without_env_file(monkeypatch)

    assert settings.fast_path_threshold == 0.85
    assert settings.fast_path_candidate_k == 10


def test_candidate_depth_is_configurable_through_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAST_PATH_CANDIDATE_K", "7")
    settings = _settings_without_env_file(monkeypatch)
    retriever = StubRetriever([])
    service = FastPathService.from_settings(retriever, settings)

    service.fast_path_lookup("query", _permissions())

    assert retriever.calls == [("query", 7)]


@pytest.mark.parametrize("threshold", ["1.5", "abc"])
def test_invalid_threshold_environment_value_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    threshold: str,
) -> None:
    monkeypatch.setenv("FAST_PATH_THRESHOLD", threshold)

    with pytest.raises(ValidationError):
        _settings_without_env_file(monkeypatch)


def test_result_model_enforces_status_invariants(
    capabilities: list[Capability],
) -> None:
    with pytest.raises(ValidationError, match="A hit requires"):
        retrieval_models.FastPathResult(status=retrieval_models.FastPathStatus.HIT)

    with pytest.raises(ValidationError, match="cannot expose"):
        retrieval_models.FastPathResult(
            status=retrieval_models.FastPathStatus.PERMISSION_FILTERED,
            capability=capabilities[0],
            score=0.91,
        )

    with pytest.raises(ValidationError, match="both candidate fields"):
        retrieval_models.FastPathResult(
            status=retrieval_models.FastPathStatus.LOW_CONFIDENCE,
            capability=capabilities[0],
        )


def test_find_agreement_returns_model_choice_in_top_k(
    capabilities: list[Capability],
) -> None:
    candidates = [_scored(capabilities[1], 0.70), _scored(capabilities[0], 0.60)]
    service, _ = _service(candidates)

    agreed = service.find_agreement(candidates, capabilities[0].capability_id)

    assert agreed is not None
    assert agreed.capability == capabilities[0]


@pytest.mark.parametrize("capability_id", [None, "", "not_a_capability"])
def test_find_agreement_needs_a_known_model_choice(
    capabilities: list[Capability],
    capability_id: str | None,
) -> None:
    candidates = [_scored(capabilities[0], 0.70)]
    service, _ = _service(candidates)

    assert service.find_agreement(candidates, capability_id) is None


def test_find_agreement_respects_top_k_and_minimum_score(
    capabilities: list[Capability],
) -> None:
    candidates = [_scored(capabilities[1], 0.70), _scored(capabilities[0], 0.60)]
    narrow = FastPathService(
        StubRetriever(candidates),
        threshold=0.85,
        candidate_k=10,
        agreement_top_k=1,
    )
    strict = FastPathService(
        StubRetriever(candidates),
        threshold=0.85,
        candidate_k=10,
        agreement_min_score=0.65,
    )
    disabled = FastPathService(
        StubRetriever(candidates),
        threshold=0.85,
        candidate_k=10,
        agreement_top_k=0,
    )

    for service in (narrow, strict, disabled):
        assert service.find_agreement(candidates, capabilities[0].capability_id) is None


def test_from_settings_reads_agreement_settings(
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAST_PATH_AGREEMENT_TOP_K", "1")
    monkeypatch.setenv("FAST_PATH_AGREEMENT_MIN_SCORE", "0.65")
    candidates = [_scored(capabilities[0], 0.60)]
    service = FastPathService.from_settings(
        StubRetriever(candidates), _settings_without_env_file(monkeypatch)
    )

    assert service.find_agreement(candidates, capabilities[0].capability_id) is None
    assert (
        service.find_agreement(
            [_scored(capabilities[0], 0.66)], capabilities[0].capability_id
        )
        is not None
    )


def _direct(candidates, margin: float | None = 0.05) -> FastPathService:
    return FastPathService(
        StubRetriever(candidates),
        threshold=0.85,
        candidate_k=10,
        direct_match_margin=margin,
    )


def test_direct_match_needs_threshold_and_margin(
    capabilities: list[Capability],
) -> None:
    clear = [_scored(capabilities[0], 0.95), _scored(capabilities[1], 0.80)]
    close = [_scored(capabilities[0], 0.90), _scored(capabilities[1], 0.87)]
    low = [_scored(capabilities[0], 0.84)]

    match = _direct(clear).direct_match(clear)
    assert match is not None
    assert match.capability == capabilities[0]
    assert _direct(close).direct_match(close) is None
    assert _direct(low).direct_match(low) is None
    assert _direct([]).direct_match([]) is None


def test_direct_match_is_off_without_a_margin(
    capabilities: list[Capability],
) -> None:
    clear = [_scored(capabilities[0], 0.99)]

    assert _direct(clear, margin=None).direct_match(clear) is None


def test_from_settings_can_turn_off_skipping_the_model(
    capabilities: list[Capability],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear = [_scored(capabilities[0], 0.99)]

    enabled = FastPathService.from_settings(
        StubRetriever(clear), _settings_without_env_file(monkeypatch)
    )
    monkeypatch.setenv("FAST_PATH_SKIP_LLM", "false")
    disabled = FastPathService.from_settings(
        StubRetriever(clear), _settings_without_env_file(monkeypatch)
    )

    assert enabled.direct_match(clear) is not None
    assert disabled.direct_match(clear) is None
