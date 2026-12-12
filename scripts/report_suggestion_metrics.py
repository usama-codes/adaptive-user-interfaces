# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Report how often implicit-signal suggestions are accepted (T5.5).

Reads the counts that ``POST /suggestions/events`` stores and prints the
acceptance rate per signal type and per capability. See
``docs/evaluation/README.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine

from adaptive_ui_service.app.core.database import create_sessionmaker
from adaptive_ui_service.app.services import suggestion_metrics

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "docs" / "evaluation" / "suggestion-metrics.json"


async def load_counts(database_url: str) -> list[dict]:
    engine = create_async_engine(database_url, poolclass=pool.NullPool)
    try:
        async with create_sessionmaker(engine)() as db:
            return await suggestion_metrics.read_counts(db)
    finally:
        await engine.dispose()


def _percent(rate: float | None) -> str:
    return "-" if rate is None else f"{rate:.0%}"


def format_table(summary: dict) -> str:
    header = (
        f"{'signal type':<16}{'shown':>7}{'accepted':>10}{'not now':>9}"
        f"{'stopped':>9}{'acceptance':>12}{'per shown':>11}"
    )
    lines = [header, "-" * len(header)]
    rows = [*summary["by_signal_type"].items(), ("all", summary["overall"])]
    for name, row in rows:
        lines.append(
            f"{name:<16}{row['shown']:>7}{row['accepted']:>10}{row['not_now']:>9}"
            f"{row['stopped']:>9}{_percent(row['acceptance_rate']):>12}"
            f"{_percent(row['acceptance_per_shown']):>11}"
        )
    return "\n".join(lines)


def report(counts: list[dict]) -> dict:
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "definition": (
            "acceptance_rate = accepted / (accepted + not_now + stopped); "
            "acceptance_per_shown = accepted / shown"
        ),
        **suggestion_metrics.summarize(counts),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="the service's database; defaults to DATABASE_URL",
    )
    parser.add_argument(
        "--out", type=Path, help=f"also write the report as JSON (e.g. {DEFAULT_OUT})"
    )
    arguments = parser.parse_args(argv)
    if not arguments.database_url:
        parser.error("set --database-url or DATABASE_URL")

    result = report(asyncio.run(load_counts(arguments.database_url)))
    print(format_table(result))
    if arguments.out:
        arguments.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"Report written to {arguments.out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
