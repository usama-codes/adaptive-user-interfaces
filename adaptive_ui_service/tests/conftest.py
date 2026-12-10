# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import pytest_asyncio
from alembic import command
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from adaptive_ui_service.app.core.config import settings
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services import llm_providers
from adaptive_ui_service.tests.postgres import TEST_DATABASE_URL, alembic_config


@pytest.fixture(autouse=True)
def reset_llm_provider_cooldowns() -> Iterator[None]:
    llm_providers.provider_pool.reset()
    yield
    llm_providers.provider_pool.reset()


@pytest.fixture(autouse=True)
def use_missing_retrieval_index(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "index_dir", tmp_path / "missing-index")


@pytest.fixture(scope="session")
def migrated_database() -> Iterator[None]:
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set")
    config = alembic_config()
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    yield
    command.downgrade(config, "base")


@pytest_asyncio.fixture
async def db_engine(migrated_database: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=pool.NullPool)
    async with engine.begin() as connection:
        await connection.execute(
            text("TRUNCATE audit_log, diffs, versions RESTART IDENTITY")
        )
    yield engine
    await engine.dispose()


@pytest.fixture
def capabilities() -> list[Capability]:
    return [
        Capability(
            capability_id="column_hide_assignee",
            name="Hide the Assignee column",
            description="Hide the Assignee column in the work-package list.",
            category="column_visibility",
            required_permissions=["view_work_packages"],
            ui_change={"action": "set_column_visibility", "target": "assignedTo"},
        ),
        Capability(
            capability_id="column_show_status",
            name="Show the Status column",
            description="Show the Status column in the work-package list.",
            category="column_visibility",
            required_permissions=["view_work_packages"],
            ui_change={"action": "set_column_visibility", "target": "status"},
        ),
        Capability(
            capability_id="view_switch_to_gantt",
            name="Show work packages as a Gantt chart",
            description="Display work packages in the Gantt representation.",
            category="view_toggles",
            required_permissions=["view_work_packages"],
            ui_change={"action": "select_view", "target": "work_packages"},
        ),
        Capability(
            capability_id="time_chart_group_by_month",
            name="Group the work-over-time chart by month",
            description="Display the work-over-time chart with monthly grouping.",
            category="time_charts",
            required_permissions=["view_work_packages"],
            ui_change={"action": "set_grouping", "target": "time_chart"},
        ),
        Capability(
            capability_id="widget_move_project_summary",
            name="Move the project summary widget",
            description="Move the project summary widget to another position.",
            category="widget_placement",
            required_permissions=["manage_dashboards"],
            ui_change={"action": "move_widget", "target": "project_summary"},
        ),
        Capability(
            capability_id="view_expand_all",
            name="Expand all work-package hierarchies",
            description="Expand all parent and child work-package rows.",
            category="view_toggles",
            required_permissions=["view_work_packages"],
            ui_change={"action": "expand_all", "target": "work_packages"},
        ),
    ]
