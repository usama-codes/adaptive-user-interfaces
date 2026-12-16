# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Write or check the option catalogue snapshot.

    python scripts/option_catalogue.py export   # write data/option_catalogue.json
    python scripts/option_catalogue.py check    # list what OpenProject has that
                                                # the snapshot lacks; exit 1 if any

Both read every active project's query form, so the snapshot holds every
filter, column, sort and grouping any project offers. Only the value lists
that are the same in every project (statuses, priorities, ...) are kept;
people, versions and other per-project values are read live by the service.

OpenProject is read with OPENPROJECT_URL and OPENPROJECT_API_TOKEN, as the
service does. After `export`, run `scripts/generate_query_capabilities.py`
and `scripts/build_index.py`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path


async def read_live(url: str | None, token: str | None):
    from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
    from adaptive_ui_service.app.services import option_catalogue

    client = OpenProjectClient(base_url=url, api_token=token, timeout=60.0)
    try:
        projects = await client.get(
            "/api/v3/projects",
            params={
                "pageSize": 1000,
                "filters": json.dumps([{"active": {"operator": "=", "values": ["t"]}}]),
            },
        )
        project_ids = [
            int(project["id"]) for project in projects["_embedded"]["elements"]
        ]
        catalogues = [
            await option_catalogue.fetch_catalogue(client, project_id)
            for project_id in [None, *project_ids]
        ]
        merged = await option_catalogue.with_global_values(
            client, option_catalogue.merge(catalogues)
        )
    finally:
        await client.close()
    return option_catalogue.for_snapshot(merged), len(project_ids)


def main(argv: list[str] | None = None) -> int:
    project_root = Path(__file__).resolve().parents[1]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    from adaptive_ui_service.app.core.config import settings
    from adaptive_ui_service.app.services import option_catalogue

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("export", "check"))
    parser.add_argument("--url", default=settings.openproject_url)
    parser.add_argument("--snapshot", type=Path, default=option_catalogue.SNAPSHOT_PATH)
    arguments = parser.parse_args(argv)

    live, project_count = asyncio.run(
        read_live(arguments.url, settings.openproject_api_token)
    )

    if arguments.command == "export":
        arguments.snapshot.write_text(
            json.dumps(live.to_json(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(
            f"Wrote {len(live.filters)} filters, {len(live.columns)} columns, "
            f"{len(live.sorts)} sorts and {len(live.groups)} groupings from "
            f"{project_count} projects to {arguments.snapshot}"
        )
        return 0

    new = option_catalogue.drift(
        option_catalogue.load_snapshot(arguments.snapshot), live
    )
    if not new:
        print("The snapshot has every option OpenProject offers.")
        return 0
    print(f"OpenProject offers {len(new)} options the snapshot lacks:")
    for item in new:
        print(f"  - {item}")
    print("Run `export`, then regenerate the capabilities and the index.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
