# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import pytest

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.retrieval import ScoredCapability
from adaptive_ui_service.app.services import router
from adaptive_ui_service.app.services.fast_path_service import FastPathService
from adaptive_ui_service.app.services.governance_service import (
    PERMISSION_REJECTED_MESSAGE,
)
from adaptive_ui_service.app.services.permissions_service import PermissionSet


class StubRetriever:
    def __init__(self, results: list[ScoredCapability]) -> None:
        self._results = results
        self.calls: list[tuple[str, int]] = []

    def retrieve(self, query: str, k: int = 5) -> list[ScoredCapability]:
        self.calls.append((query, k))
        return list(self._results[:k])


VALID_INTENT = {
    "action": "hide",
    "target_capability_id": "column_hide_assignee",
    "destination": None,
    "confidence": 0.95,
    "clarification_question": None,
}


def test_route_returns_ok_on_fast_path_hit(capabilities: list[Capability]) -> None:
    retriever = StubRetriever(
        [ScoredCapability(capability=capabilities[0], score=0.92)]
    )
    fast_path = FastPathService(retriever=retriever, threshold=0.80, candidate_k=10)
    permissions = PermissionSet(
        user_id=1,
        project_id=10,
        permissions=["view_work_packages"],
    )

    decision = router.route(
        VALID_INTENT,
        permissions,
        fast_path,
        query_text="Hide the Assignee column",
    )

    assert decision.status == "ok"
    assert decision.intent == VALID_INTENT
    assert decision.capability == capabilities[0]
    assert decision.message == capabilities[0].name
    assert retriever.calls == [("Hide the Assignee column", 10)]


def test_route_returns_slow_path_placeholder_on_low_confidence(
    capabilities: list[Capability],
) -> None:
    retriever = StubRetriever(
        [ScoredCapability(capability=capabilities[0], score=0.61)]
    )
    fast_path = FastPathService(retriever=retriever, threshold=0.80, candidate_k=10)
    permissions = PermissionSet(
        user_id=1,
        project_id=10,
        permissions=["view_work_packages"],
    )

    # The model chose a different capability, so there is no agreement either.
    intent = {**VALID_INTENT, "target_capability_id": capabilities[1].capability_id}
    decision = router.route(intent, permissions, fast_path)

    assert decision.status == "fallback"
    assert decision.intent == intent
    assert decision.capability is None
    assert decision.message == router.SLOW_PATH_PLACEHOLDER_MESSAGE
    assert retriever.calls == [("hide column show status", 10)]


def test_route_returns_rejected_on_permission_filtered(
    capabilities: list[Capability],
) -> None:
    elevated = capabilities[4]
    retriever = StubRetriever([ScoredCapability(capability=elevated, score=0.94)])
    fast_path = FastPathService(retriever=retriever, threshold=0.80, candidate_k=10)
    permissions = PermissionSet(
        user_id=2,
        project_id=10,
        permissions=["view_work_packages"],
    )

    decision = router.route(
        {
            "action": "move",
            "target_capability_id": elevated.capability_id,
            "destination": "sidebar",
            "confidence": 0.93,
            "clarification_question": None,
        },
        permissions,
        fast_path,
        query_text="Move the project summary widget",
    )

    assert decision.status == "rejected"
    assert decision.capability is None
    assert decision.message == (
        f'{PERMISSION_REJECTED_MESSAGE} It needs the "Manage dashboards" permission.'
    )


def test_route_short_circuits_normalization_fallback(
    capabilities: list[Capability],
) -> None:
    retriever = StubRetriever(
        [ScoredCapability(capability=capabilities[0], score=0.99)]
    )
    fast_path = FastPathService(retriever=retriever, threshold=0.80, candidate_k=10)
    permissions = PermissionSet(
        user_id=1,
        project_id=10,
        permissions=["view_work_packages"],
    )
    fallback_intent = {
        "action": "clarify",
        "target_capability_id": None,
        "destination": None,
        "confidence": 0.1,
        "clarification_question": "I couldn't understand that request. Try rephrasing.",
    }

    decision = router.route(
        fallback_intent,
        permissions,
        fast_path,
        query_text="asdf qwer",
    )

    assert decision.status == "fallback"
    assert decision.intent == fallback_intent
    assert decision.capability is None
    assert decision.message == "I couldn't understand that request. Try rephrasing."
    assert retriever.calls == []


def _viewer() -> PermissionSet:
    return PermissionSet(
        user_id=1,
        project_id=10,
        permissions=["view_work_packages"],
    )


def test_route_accepts_low_score_match_the_model_agrees_with(
    capabilities: list[Capability],
) -> None:
    retriever = StubRetriever(
        [
            ScoredCapability(capability=capabilities[1], score=0.66),
            ScoredCapability(capability=capabilities[0], score=0.64),
        ]
    )
    fast_path = FastPathService(retriever=retriever, threshold=0.85, candidate_k=10)

    decision = router.route(
        VALID_INTENT, _viewer(), fast_path, query_text="hide assignee"
    )

    assert decision.status == "ok"
    assert decision.capability == capabilities[0]


def test_route_ignores_model_choice_outside_top_k(
    capabilities: list[Capability],
) -> None:
    retriever = StubRetriever(
        [
            ScoredCapability(capability=capabilities[1], score=0.70),
            ScoredCapability(capability=capabilities[2], score=0.69),
            ScoredCapability(capability=capabilities[3], score=0.68),
            ScoredCapability(capability=capabilities[0], score=0.67),
        ]
    )
    fast_path = FastPathService(retriever=retriever, threshold=0.85, candidate_k=10)

    decision = router.route(
        VALID_INTENT, _viewer(), fast_path, query_text="hide assignee"
    )

    assert decision.status == "fallback"
    assert decision.capability is None


def test_route_ignores_model_choice_below_minimum_score(
    capabilities: list[Capability],
) -> None:
    retriever = StubRetriever(
        [ScoredCapability(capability=capabilities[0], score=0.42)]
    )
    fast_path = FastPathService(retriever=retriever, threshold=0.85, candidate_k=10)

    decision = router.route(
        VALID_INTENT, _viewer(), fast_path, query_text="hide assignee"
    )

    assert decision.status == "fallback"


def test_route_rejects_agreed_match_without_permission(
    capabilities: list[Capability],
) -> None:
    elevated = capabilities[4]
    retriever = StubRetriever([ScoredCapability(capability=elevated, score=0.62)])
    fast_path = FastPathService(retriever=retriever, threshold=0.85, candidate_k=10)

    decision = router.route(
        {
            **VALID_INTENT,
            "action": "move",
            "target_capability_id": elevated.capability_id,
            "destination": "sidebar",
        },
        _viewer(),
        fast_path,
        query_text="move the summary widget",
    )

    assert decision.status == "rejected"
    assert decision.capability is None
    assert decision.message == (
        f'{PERMISSION_REJECTED_MESSAGE} It needs the "Manage dashboards" permission.'
    )


def test_intent_for_match_has_the_normalized_intent_shape(
    capabilities: list[Capability],
) -> None:
    hide = router.intent_for_match(
        ScoredCapability(capability=capabilities[0], score=1.0000002)
    )
    show = router.intent_for_match(
        ScoredCapability(capability=capabilities[1], score=0.9)
    )
    move = router.intent_for_match(
        ScoredCapability(capability=capabilities[4], score=0.9)
    )

    assert hide == {
        "action": "hide",
        "target_capability_id": "column_hide_assignee",
        "destination": None,
        "confidence": 1.0,
        "clarification_question": None,
    }
    assert show["action"] == "show"
    assert move["action"] == "move"


def test_route_prefers_the_model_choice_over_a_close_retrieval_hit(
    capabilities: list[Capability],
) -> None:
    retriever = StubRetriever(
        [
            ScoredCapability(capability=capabilities[1], score=0.90),
            ScoredCapability(capability=capabilities[0], score=0.88),
        ]
    )
    fast_path = FastPathService(retriever=retriever, threshold=0.85, candidate_k=10)

    decision = router.route(
        VALID_INTENT, _viewer(), fast_path, query_text="assignee column"
    )

    assert decision.status == "ok"
    assert decision.capability == capabilities[0]


def test_a_change_the_widget_cannot_apply_is_explained_not_stored(
    capabilities: list[Capability],
) -> None:
    grouping_row = capabilities[3]
    retriever = StubRetriever([ScoredCapability(capability=grouping_row, score=0.95)])
    fast_path = FastPathService(retriever=retriever, threshold=0.80, candidate_k=10)

    decision = router.route(
        {**VALID_INTENT, "target_capability_id": grouping_row.capability_id},
        _viewer(),
        fast_path,
        query_text="toggle the grouping row",
    )

    assert decision.status == "fallback"
    assert decision.capability is None
    assert grouping_row.name in decision.message
    assert "can't make that kind of change" in decision.message
    assert not router.wants_slow_path(decision)


def test_permissions_are_checked_before_saying_a_change_cannot_be_applied(
    capabilities: list[Capability],
) -> None:
    manage_widget = Capability(
        capability_id="member_widget_manage",
        name="Manage the project members widget",
        description="Manage the project members displayed in the members widget.",
        category="widget_placement",
        required_permissions=["manage_members"],
        ui_change={"action": "manage_widget", "target": "members"},
    )
    retriever = StubRetriever([ScoredCapability(capability=manage_widget, score=0.95)])
    fast_path = FastPathService(retriever=retriever, threshold=0.80, candidate_k=10)

    decision = router.route(VALID_INTENT, _viewer(), fast_path, query_text="members")

    assert decision.status == "rejected"
    assert decision.message == (
        f'{PERMISSION_REJECTED_MESSAGE} It needs the "Manage members" permission.'
    )


def test_a_slow_path_proposal_the_widget_cannot_apply_is_not_approved(
    capabilities: list[Capability],
) -> None:
    decision = router.route_proposal(VALID_INTENT, capabilities[3], _viewer())

    assert decision.status == "fallback"
    assert decision.capability is None


def test_a_compose_intent_goes_to_the_slow_path(capabilities: list[Capability]) -> None:
    retriever = StubRetriever(
        [ScoredCapability(capability=capabilities[0], score=0.95)]
    )
    fast_path = FastPathService(retriever=retriever, threshold=0.80, candidate_k=10)
    compose = {**VALID_INTENT, "action": "compose", "target_capability_id": None}

    decision = router.route(compose, _viewer(), fast_path, query_text="focus mode")

    assert decision.status == "fallback"
    assert router.wants_slow_path(decision)


@pytest.mark.parametrize(
    ("text", "several"),
    [
        ("show my overdue work packages sorted by due date, newest first", True),
        ("hide the author and the type columns", True),
        ("focus mode for my overdue tasks", True),
        ("set up a planning view", True),
        ("Hide the Status column", False),
        ("Switch work packages to Gantt view", False),
        ("show my open work packages sorted by due date", True),
        # The chart's time scale is one change (T5.7).
        ("Display the timeline grouped by month", False),
        ("Show the chart grouped by week instead of month", False),
        ("show closed work packages grouped by version", True),
        ("Group the work chart by week", False),
        ("Move the project summary widget to the bottom", False),
    ],
)
def test_requests_that_name_several_changes(text: str, several: bool) -> None:
    assert router.names_several_changes(text) is several


def test_a_composite_intent_is_named_compose(capabilities: list[Capability]) -> None:
    composite = capabilities[0].model_copy(
        update={
            "ui_change": {
                "action": "composite",
                "target": "view",
                "value": [capabilities[0].ui_change, capabilities[1].ui_change],
            }
        }
    )

    assert router.intent_for_capability(composite, 0.9)["action"] == "compose"
