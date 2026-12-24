# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""An in-memory OpenProject for testing edits (T7.4, T7.5).

It keeps work packages, time entries and comments, knows who sent each request (API
token or login cookie), checks lock versions and roles as OpenProject does, and lists
every write it was sent in ``writes``. Mount it with ``respx``.
"""

from __future__ import annotations

import json
import re
from base64 import b64decode
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

SERVICE_TOKEN = "service-token"
COOKIE = "_open_project_session"
STATUSES = {1: "New", 7: "In progress", 12: "Closed"}
CHANGE_PERMISSION = "edit_work_packages"


class FakeOpenProject:
    def __init__(self, members: dict[int, dict[int, list[str]]]) -> None:
        """``members`` holds each user's permissions by project."""
        self.members = members
        self.work_packages: dict[int, dict[str, Any]] = {}
        self.time_entries: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, str] = {}
        self.writes: list[dict[str, Any]] = []
        # Set to answer the next write with this instead.
        self.next_write: httpx.Response | Exception | None = None
        self._next_id = 900

    def add(self, work_package_id: int, project_id: int, **fields: Any) -> None:
        self.work_packages[work_package_id] = {
            "project": project_id,
            "lockVersion": 3,
            "subject": f"Work package {work_package_id}",
            "status": 1,
            "assignee": None,
            "startDate": "2027-01-04",
            "dueDate": "2027-01-08",
            "percentageDone": 0,
            **fields,
        }

    # -- requests ---------------------------------------------------------------

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = urlparse(str(request.url))
        path = url.path.removeprefix("/api/v3")
        user = self._user(request)
        if user is None:
            return _error(401, "You need to be authenticated.")
        if request.method == "GET":
            return self._get(path, parse_qs(url.query), user)
        if path.endswith("/form"):
            # Forms are posted but only describe what could be saved.
            return _error(404, "Not found.")
        body = json.loads(request.content or b"{}")
        self.writes.append(
            {"method": request.method, "path": path, "user": user, "body": body}
        )
        if self.next_write is not None:
            reply, self.next_write = self.next_write, None
            if isinstance(reply, Exception):
                raise reply
            return reply
        return self._write(request.method, path, body, user)

    def _user(self, request: httpx.Request) -> int | str | None:
        header = request.headers.get("authorization", "")
        if header.startswith("Basic "):
            token = b64decode(header[6:]).decode().partition(":")[2]
        else:
            cookies = SimpleCookie(request.headers.get("cookie", ""))
            token = cookies[COOKIE].value if COOKIE in cookies else ""
            same_origin = request.headers.get("x-requested-with") == "XMLHttpRequest"
            if request.method != "GET" and not same_origin:
                return None
        if token == SERVICE_TOKEN:
            return "service"
        match = re.fullmatch(r"user-(\d+)", token)
        return int(match[1]) if match else None

    def _may(self, user: int | str, project: int, *any_of: str) -> bool:
        held = self.members.get(user, {}).get(project, [])  # type: ignore[arg-type]
        return user == "service" or any(name in held for name in any_of)

    def _get(self, path: str, query: dict, user: int | str) -> httpx.Response:
        if path == "/users/me":
            return httpx.Response(200, json={"id": 1 if user == "service" else user})
        if path == "/memberships":
            filters = json.loads(query["filters"][0])
            asked = int(filters[0]["principal"]["values"][0])
            elements = [
                {
                    "_links": {"project": {"href": f"/api/v3/projects/{project}"}},
                    "_embedded": {"roles": [{"id": asked * 1000 + project}]},
                }
                for project in self.members.get(asked, {})
            ]
            return httpx.Response(200, json={"_embedded": {"elements": elements}})
        if match := re.fullmatch(r"/roles/(\d+)", path):
            owner, project = divmod(int(match[1]), 1000)
            permissions = self.members[owner][project]
            return httpx.Response(200, json={"permissions": permissions})
        if match := re.fullmatch(r"(?:/projects/(\d+))?/work_packages", path):
            wanted = json.loads(query["filters"][0])[0]["id"]["values"]
            rows = [
                self._row(item)
                for item, fields in self.work_packages.items()
                if str(item) in wanted
                and (match[1] is None or fields["project"] == int(match[1]))
                and self._may(user, fields["project"], "view_work_packages")
            ]
            return httpx.Response(200, json={"_embedded": {"elements": rows}})
        if match := re.fullmatch(r"/time_entries/(\d+)", path):
            entry = self.time_entries.get(int(match[1]))
            return httpx.Response(200, json=entry) if entry else _error(404, "Gone.")
        return _error(404, "Not found.")

    def _write(
        self, method: str, path: str, body: dict, user: int | str
    ) -> httpx.Response:
        if method == "PATCH" and (match := re.fullmatch(r"/work_packages/(\d+)", path)):
            return self._change(int(match[1]), body, user)
        if method == "POST" and path == "/time_entries":
            target = int(body["_links"]["workPackage"]["href"].rsplit("/", 1)[-1])
            project = self.work_packages[target]["project"]
            if not self._may(user, project, "log_time", "log_own_time"):
                return _error(403, "You are not authorized to access this resource.")
            self._next_id += 1
            entry = {
                "id": self._next_id,
                "hours": body["hours"],
                "spentOn": body["spentOn"],
                "updatedAt": "2027-01-05T08:00:00Z",
            }
            self.time_entries[self._next_id] = entry
            return httpx.Response(201, json=entry)
        if method == "DELETE" and (match := re.fullmatch(r"/time_entries/(\d+)", path)):
            self.time_entries.pop(int(match[1]))
            return httpx.Response(204)
        if match := re.fullmatch(r"/work_packages/(\d+)/activities", path):
            project = self.work_packages[int(match[1])]["project"]
            if not self._may(user, project, "add_work_package_comments"):
                return _error(403, "You are not authorized to access this resource.")
            self._next_id += 1
            self.comments[self._next_id] = body["comment"]["raw"]
            return httpx.Response(201, json={"id": self._next_id})
        return _error(404, "Not found.")

    def _change(self, target: int, body: dict, user: int | str) -> httpx.Response:
        fields = self.work_packages[target]
        status_only = set(body.get("_links", {})) == {"status"} and len(body) == 2
        allowed = [CHANGE_PERMISSION] + ["change_work_package_status"] * status_only
        if not self._may(user, fields["project"], *allowed):
            return _error(403, "You are not authorized to access this resource.")
        if body["lockVersion"] != fields["lockVersion"]:
            return _error(409, "Could not update because of conflicting modifications.")
        for name, link in body.get("_links", {}).items():
            href = link["href"]
            fields[name] = int(href.rsplit("/", 1)[-1]) if href else None
        fields.update(
            {k: v for k, v in body.items() if k not in ("lockVersion", "_links")}
        )
        fields["lockVersion"] += 1
        return httpx.Response(200, json=self._row(target))

    def _row(self, work_package_id: int) -> dict[str, Any]:
        fields = dict(self.work_packages[work_package_id])
        status, assignee = fields.pop("status"), fields.pop("assignee")
        project = fields.pop("project")
        return {
            "id": work_package_id,
            **fields,
            "_links": {
                "project": {"href": f"/api/v3/projects/{project}"},
                "status": {
                    "href": f"/api/v3/statuses/{status}",
                    "title": STATUSES[status],
                },
                "assignee": (
                    {"href": f"/api/v3/users/{assignee}", "title": f"User {assignee}"}
                    if assignee
                    else {"href": None}
                ),
            },
        }


def _error(status: int, message: str) -> httpx.Response:
    return httpx.Response(status, json={"_type": "Error", "message": message})
