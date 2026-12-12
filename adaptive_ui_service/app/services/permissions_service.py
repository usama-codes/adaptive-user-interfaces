# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import asyncio
import json
from dataclasses import dataclass

from adaptive_ui_service.app.core.openproject_client import OpenProjectClient


@dataclass
class Membership:
    project_id: int
    project_name: str
    role_ids: list[int]


@dataclass
class PermissionSet:
    user_id: int
    project_id: int
    permissions: list[str]


def _extract_project_id(href: str) -> int:
    return int(href.rstrip("/").split("/")[-1])


def _extract_role_ids(element: dict) -> list[int]:
    embedded_roles = element.get("_embedded", {}).get("roles", [])
    if embedded_roles:
        return [role["id"] for role in embedded_roles]

    link_roles = element.get("_links", {}).get("roles", [])
    return [_extract_project_id(role["href"]) for role in link_roles]


async def get_user_memberships(
    user_id: int, client: OpenProjectClient
) -> list[Membership]:
    filters = json.dumps([{"principal": {"operator": "=", "values": [str(user_id)]}}])
    data = await client.get("/api/v3/memberships", params={"filters": filters})

    elements = data.get("_embedded", {}).get("elements", [])
    memberships = []

    for element in elements:
        project_link = element["_links"]["project"]
        memberships.append(
            Membership(
                project_id=_extract_project_id(project_link["href"]),
                project_name=project_link.get("title", ""),
                role_ids=_extract_role_ids(element),
            )
        )

    return memberships


async def get_role_permissions(role_id: int, client: OpenProjectClient) -> list[str]:
    data = await client.get(f"/api/v3/roles/{role_id}")
    return data.get("permissions", [])


async def _permission_set_for(
    user_id: int,
    membership: Membership,
    client: OpenProjectClient,
) -> PermissionSet:
    role_permissions_lists = await asyncio.gather(
        *[get_role_permissions(role_id, client) for role_id in membership.role_ids]
    )
    permissions = list(
        dict.fromkeys(
            permission
            for role_permissions in role_permissions_lists
            for permission in role_permissions
        )
    )
    return PermissionSet(
        user_id=user_id,
        project_id=membership.project_id,
        permissions=permissions,
    )


async def get_user_permissions(
    user_id: int, project_id: int, client: OpenProjectClient
) -> PermissionSet:
    memberships = await get_user_memberships(user_id, client)
    project_membership = next(
        (
            membership
            for membership in memberships
            if membership.project_id == project_id
        ),
        None,
    )

    if project_membership is None:
        return PermissionSet(user_id=user_id, project_id=project_id, permissions=[])

    return await _permission_set_for(user_id, project_membership, client)


async def resolve_permissions(
    user_id: int,
    project_id: int | None,
    client: OpenProjectClient,
) -> PermissionSet:
    """Resolve permissions for ``project_id``, or the user's first project if None.

    A user with no memberships gets an empty set with ``project_id`` 0.
    """
    if project_id is not None:
        return await get_user_permissions(user_id, project_id, client)

    memberships = await get_user_memberships(user_id, client)
    if not memberships:
        return PermissionSet(user_id=user_id, project_id=0, permissions=[])

    return await _permission_set_for(user_id, memberships[0], client)
