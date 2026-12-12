# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import asyncio
import json
from pathlib import Path

import pytest
from sqlalchemy import inspect, pool, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from adaptive_ui_service.app.core.database import create_sessionmaker
from adaptive_ui_service.app.services import suggestion_metrics
from adaptive_ui_service.tests.postgres import TEST_DATABASE_URL, requires_postgres
from scripts import report_suggestion_metrics


def _row(signal_type: str, outcome: str, count: int, capability_id: str = "c") -> dict:
    return {
        "signal_type": signal_type,
        "capability_id": capability_id,
        "outcome": outcome,
        "count": count,
    }


ROWS = [
    _row("column_hidden", "shown", 10, "column_hide_author"),
    _row("column_hidden", "accepted", 3, "column_hide_author"),
    _row("column_hidden", "not_now", 1, "column_hide_author"),
    _row("column_hidden", "shown", 2, "column_hide_type"),
    _row("column_hidden", "stopped", 1, "column_hide_type"),
    _row("filter_applied", "shown", 4, "query_filter_assigned_to_me"),
]


def test_acceptance_is_accepted_out_of_answered_per_signal_type() -> None:
    summary = suggestion_metrics.summarize(ROWS)

    assert summary["by_signal_type"]["column_hidden"] == {
        "shown": 12,
        "accepted": 3,
        "not_now": 1,
        "stopped": 1,
        "answered": 5,
        "acceptance_rate": 0.6,
        "acceptance_per_shown": 0.25,
        "not_now_rate": 0.2,
        "stop_rate": 0.2,
    }
    assert summary["overall"]["shown"] == 16
    assert summary["overall"]["acceptance_rate"] == 0.6


def test_a_signal_type_nobody_answered_has_no_rate() -> None:
    filter_row = suggestion_metrics.summarize(ROWS)["by_signal_type"]["filter_applied"]

    assert filter_row["answered"] == 0
    assert filter_row["acceptance_rate"] is None
    assert filter_row["acceptance_per_shown"] == 0.0


def test_capabilities_are_reported_and_a_missing_one_is_null() -> None:
    summary = suggestion_metrics.summarize(
        [*ROWS, _row("column_hidden", "shown", 1, "")]
    )

    capabilities = [
        (row["signal_type"], row["capability_id"]) for row in summary["by_capability"]
    ]
    assert capabilities == [
        ("column_hidden", None),
        ("column_hidden", "column_hide_author"),
        ("column_hidden", "column_hide_type"),
        ("filter_applied", "query_filter_assigned_to_me"),
    ]
    assert summary["by_capability"][1]["acceptance_rate"] == 0.75


def test_no_events_report_zero_counts() -> None:
    summary = suggestion_metrics.summarize([])

    assert summary["by_signal_type"] == {}
    assert summary["overall"]["shown"] == 0
    assert summary["overall"]["acceptance_rate"] is None


def test_the_report_prints_a_row_per_signal_type_and_a_total() -> None:
    table = report_suggestion_metrics.format_table(
        report_suggestion_metrics.report(ROWS)
    )

    lines = table.splitlines()
    assert lines[0].split() == [
        "signal",
        "type",
        "shown",
        "accepted",
        "not",
        "now",
        "stopped",
        "acceptance",
        "per",
        "shown",
    ]
    assert lines[2].split() == ["column_hidden", "12", "3", "1", "1", "60%", "25%"]
    assert lines[3].split() == ["filter_applied", "4", "0", "0", "0", "-", "0%"]
    assert lines[4].split() == ["all", "16", "3", "1", "1", "60%", "19%"]


def test_the_report_needs_a_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(SystemExit):
        report_suggestion_metrics.main([])


@requires_postgres
@pytest.mark.asyncio
async def test_each_event_adds_one_to_its_count(db_engine: AsyncEngine) -> None:
    async with create_sessionmaker(db_engine)() as db:
        for outcome in ("shown", "shown", "accepted"):
            await suggestion_metrics.record_event(
                db,
                signal_type="column_hidden",
                capability_id="column_hide_author",
                outcome=outcome,
            )
        await suggestion_metrics.record_event(
            db, signal_type="column_hidden", capability_id=None, outcome="shown"
        )

        counts = await suggestion_metrics.read_counts(db)

    assert counts == [
        _row("column_hidden", "shown", 1, ""),
        _row("column_hidden", "accepted", 1, "column_hide_author"),
        _row("column_hidden", "shown", 2, "column_hide_author"),
    ]


@requires_postgres
def test_only_counts_are_stored(migrated_database: None) -> None:
    async def columns() -> list[str]:
        engine = create_async_engine(TEST_DATABASE_URL, poolclass=pool.NullPool)
        async with engine.connect() as connection:
            found = await connection.run_sync(
                lambda sync_conn: inspect(sync_conn).get_columns(
                    "suggestion_event_counts"
                )
            )
        await engine.dispose()
        return [column["name"] for column in found]

    assert asyncio.run(columns()) == [
        "capability_id",
        "signal_type",
        "outcome",
        "count",
    ]


@requires_postgres
def test_the_report_script_reads_the_database(
    migrated_database: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    async def record() -> None:
        engine = create_async_engine(TEST_DATABASE_URL, poolclass=pool.NullPool)
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE suggestion_event_counts"))
        async with create_sessionmaker(engine)() as db:
            for outcome in ("shown", "accepted"):
                await suggestion_metrics.record_event(
                    db,
                    signal_type="sort_applied",
                    capability_id="query_sort_due_date",
                    outcome=outcome,
                )
        await engine.dispose()

    asyncio.run(record())
    out = tmp_path / "metrics.json"

    assert (
        report_suggestion_metrics.main(
            ["--database-url", TEST_DATABASE_URL, "--out", str(out)]
        )
        == 0
    )

    assert "sort_applied" in capsys.readouterr().out
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["by_signal_type"]["sort_applied"]["acceptance_rate"] == 1.0
