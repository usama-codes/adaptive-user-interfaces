# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Add a fast-path capability for each status, type and priority in the option
catalogue snapshot, and for each grouping the manifest does not have yet; for
the calendar and boards, one per type, "assigned to me", and each calendar view.

The generated entries name values, not ids ("In progress", not 7): the
service turns names into this instance's ids when it applies them. Entries
whose ids start with a generated prefix are replaced on every run; hand-written
entries are never changed. Rebuild the index afterwards.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PERMISSIONS = ["view_work_packages"]
CATEGORY = "work_package_query"
# The calendar and boards (T7.3): filters only, and each needs its module's
# view permission as well.
PAGES = {
    "calendar": {
        "name": "calendar",
        "on": "in the calendar",
        "permissions": ["view_work_packages", "view_calendar"],
        "category": "calendar_query",
    },
    "board": {
        "name": "board",
        "on": "on the board",
        "permissions": ["view_work_packages", "show_board_views"],
        "category": "board_query",
    },
}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def plural(word: str) -> str:
    head, _, last = word.rpartition(" ")
    if last.endswith("y") and last[-2:-1] not in "aeiou":
        last = last[:-1] + "ies"
    elif last.endswith(("s", "x", "ch", "sh")):
        last += "es"
    else:
        last += "s"
    return f"{head} {last}".strip()


def entry(capability_id, name, description, value, examples, taken):
    return {
        "capability_id": capability_id,
        "name": name,
        "description": description,
        "category": CATEGORY,
        "required_permissions": PERMISSIONS,
        "ui_change": {"action": "set_query", "target": "work_packages", "value": value},
        "examples": [e for e in dict.fromkeys(examples) if e.lower() not in taken],
    }


def page_entry(target, capability_id, name, description, change, examples, taken):
    page = PAGES[target]
    return {
        "capability_id": capability_id,
        "name": name,
        "description": description,
        "category": page["category"],
        "required_permissions": page["permissions"],
        "ui_change": change,
        "examples": [e for e in dict.fromkeys(examples) if e.lower() not in taken],
    }


def page_capabilities(catalogue, taken) -> list[dict]:
    from adaptive_ui_service.app.services.option_catalogue import CALENDAR_VIEWS

    generated = []
    for target, page in PAGES.items():
        word, on = page["name"], page["on"]
        generated.append(
            page_entry(
                target,
                f"{target}_assigned_to_me",
                f"Show only my work packages {on}",
                f"Filter the {word} to work packages assigned to me.",
                {
                    "action": "set_query",
                    "target": target,
                    "value": only("assignee", "me"),
                },
                [
                    f"only my tasks {on}",
                    f"show only work assigned to me {on}",
                    f"filter the {word} to my work packages",
                    f"just mine {on}",
                ],
                taken,
            )
        )
        for value in catalogue.filters["type"].values or ():
            low, many = value.name.lower(), plural(value.name.lower())
            generated.append(
                page_entry(
                    target,
                    f"{target}_type_{slug(value.name)}",
                    f"Show only {plural(value.name)} {on}",
                    f"Filter the {word} to work packages of type {value.name}.",
                    {
                        "action": "set_query",
                        "target": target,
                        "value": only("type", value.name),
                    },
                    [
                        f"only {many} {on}",
                        f"show only {low} work packages {on}",
                        f"filter the {word} by type {low}",
                    ],
                    taken,
                )
            )
    for view in CALENDAR_VIEWS:
        generated.append(
            page_entry(
                "calendar",
                f"calendar_view_{view}",
                f"Show the calendar by {view}",
                f"Switch the calendar to its {view} view.",
                {"action": "set_calendar_view", "target": "calendar", "value": view},
                [
                    f"show the calendar by {view}",
                    f"{view} view in the calendar",
                    f"switch the calendar to {view}",
                    f"{view}ly calendar",
                ],
                taken,
            )
        )
    return generated


def only(field, value_name):
    return {"filters": [{"field": field, "operator": "=", "values": [value_name]}]}


def generate(catalogue, manifest) -> list[dict]:
    from adaptive_ui_service.app.services.option_catalogue import (
        GENERATED_PREFIXES as PREFIXES,
    )

    taken = {
        example.lower()
        for capability in manifest
        if not capability["capability_id"].startswith(PREFIXES)
        for example in capability.get("examples", [])
    }
    generated: list[dict] = []

    for value in catalogue.filters["status"].values or ():
        low = value.name.lower()
        generated.append(
            entry(
                f"query_status_{slug(value.name)}",
                f"Show only work packages with status {value.name}",
                "Filter the work-package list to work packages whose status is "
                f"{value.name}.",
                only("status", value.name),
                [
                    f"only {low} work packages",
                    f"show work packages that are {low}",
                    f"filter by status {low}",
                    f"status is {low}",
                    f"just the {low} ones",
                ],
                taken,
            )
        )

    for value in catalogue.filters["type"].values or ():
        low, many = value.name.lower(), plural(value.name.lower())
        generated.append(
            entry(
                f"query_type_{slug(value.name)}",
                f"Show only {plural(value.name)}",
                f"Filter the work-package list to work packages of type {value.name}.",
                only("type", value.name),
                [
                    f"only {many}",
                    f"show only {low} work packages",
                    f"filter by type {low}",
                    f"type is {low}",
                    f"just the {many}",
                ],
                taken,
            )
        )

    for value in catalogue.filters["priority"].values or ():
        low = value.name.lower()
        generated.append(
            entry(
                f"query_priority_{slug(value.name)}",
                f"Show only {value.name} priority work packages",
                "Filter the work-package list to work packages with priority "
                f"{value.name}.",
                only("priority", value.name),
                [
                    f"only {low} priority work packages",
                    f"show {low} priority tasks",
                    f"filter by priority {low}",
                    f"priority is {low}",
                ],
                taken,
            )
        )

    grouped = set()
    for capability in manifest:
        change = capability["ui_change"]
        if change.get("action") == "set_query" and change["value"].get("group_by"):
            try:
                grouped.add(catalogue.group(change["value"]["group_by"]))
            except ValueError:
                pass
    for group_id, label in catalogue.groups.items():
        if group_id in grouped or group_id.startswith("customField"):
            continue
        low = label.lower()
        generated.append(
            entry(
                f"query_group_by_{slug(group_id)}",
                f"Group work packages by {label}",
                f"Group the rows of the work-package list by {label}.",
                {"group_by": group_id},
                [
                    f"group work packages by {low}",
                    f"group by {low}",
                    f"organize the list by {low}",
                ],
                taken,
            )
        )
    return generated + page_capabilities(catalogue, taken)


def main(argv: list[str] | None = None) -> int:
    project_root = Path(__file__).resolve().parents[1]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    from adaptive_ui_service.app.models.capability import MANIFEST_PATH
    from adaptive_ui_service.app.services import option_catalogue

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    parser.add_argument("--snapshot", type=Path, default=option_catalogue.SNAPSHOT_PATH)
    arguments = parser.parse_args(argv)

    manifest = json.loads(arguments.manifest.read_text(encoding="utf-8"))
    kept = [
        c
        for c in manifest
        if not c["capability_id"].startswith(option_catalogue.GENERATED_PREFIXES)
    ]
    generated = generate(option_catalogue.load_snapshot(arguments.snapshot), kept)
    arguments.manifest.write_text(
        json.dumps(kept + generated, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(
        f"{len(kept)} hand-written and {len(generated)} generated capabilities "
        f"in {arguments.manifest}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
