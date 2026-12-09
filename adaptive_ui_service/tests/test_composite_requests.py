import pytest

from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.models.retrieval import ScoredCapability
from adaptive_ui_service.app.services import composite_requests


def _capability(capability_id: str, ui_change: dict) -> Capability:
    return Capability(
        capability_id=capability_id,
        name=capability_id,
        description=capability_id,
        category="test",
        required_permissions=[],
        ui_change=ui_change,
    )


def _query(value: dict) -> dict:
    return {"action": "set_query", "target": "work_packages", "value": value}


MY_TASKS = _capability(
    "query_filter_assigned_to_me",
    _query(
        {"filters": [{"field": "assigneeOrGroup", "operator": "=", "values": ["me"]}]}
    ),
)
SORT_DUE = _capability(
    "query_sort_due_date", _query({"sort_by": {"field": "dueDate", "direction": "asc"}})
)
HIDE_TYPE = _capability(
    "column_hide_type",
    {"action": "set_column_visibility", "target": "type", "value": False},
)
COLLAPSE = _capability(
    "view_collapse_all", {"action": "collapse_all", "target": "work_packages"}
)

# What retrieval returns for each clause in these tests.
MATCHES = {
    "show my tasks": (MY_TASKS, 0.8),
    "my tasks": (MY_TASKS, 0.8),
    "sorted by due date": (SORT_DUE, 0.75),
    "hide the type column": (HIDE_TYPE, 0.9),
    "collapse every parent": (COLLAPSE, 0.7),
    "child row": (COLLAPSE, 0.7),
    "show my tasks please": (MY_TASKS, 0.8),
}


def retrieve(text: str) -> list[ScoredCapability]:
    capability, score = MATCHES.get(text, (HIDE_TYPE, 0.2))
    return [ScoredCapability(capability=capability, score=score)]


@pytest.mark.parametrize(
    "text",
    [
        "show my tasks sorted by due date",
        "show my tasks, hide the type column",
        "my tasks and hide the type column",
        "focus mode for my overdue tasks",
        "a triage view of open bugs",
        "a view for my overdue work",
    ],
)
def test_requests_for_several_changes_are_spotted(text: str) -> None:
    assert composite_requests.looks_composite(text, retrieve)


@pytest.mark.parametrize(
    "text",
    [
        "show my tasks",
        "hide the type column",
        "show my tasks, please",
        "switch to the board view",
        "remove the due date column from this view",
        "toggle the grouping row in the work-package view",
        # Two changes the widget cannot compose.
        "collapse every parent and child row",
        # The same change twice.
        "show my tasks and my tasks",
    ],
)
def test_single_changes_are_not_composite(text: str) -> None:
    assert not composite_requests.looks_composite(text, retrieve)


def test_clauses_split_on_sorting_and_grouping_words() -> None:
    assert composite_requests.clauses("Only my open tasks grouped by status") == [
        "only my open tasks",
        "grouped by status",
    ]
