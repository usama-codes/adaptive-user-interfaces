# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import asyncio
import json
from dataclasses import dataclass, field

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


@dataclass(frozen=True)
class ProjectAccess:
    """The user's permissions in every project they are a member of (T6.4).

    ``project_id`` is the project the request is made in, if any.
    """

    user_id: int
    project_id: int | None
    permissions_by_project: dict[int, frozenset[str]]
    project_names: dict[int, str] = field(default_factory=dict)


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
    # Without a page size, projects past the first page look like non-memberships.
    data = await client.get(
        "/api/v3/memberships", params={"filters": filters, "pageSize": "-1"}
    )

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


async def resolve_project_access(
    user_id: int,
    project_id: int | None,
    client: OpenProjectClient,
) -> ProjectAccess:
    """Resolve the user's permissions in all their projects."""
    memberships = await get_user_memberships(user_id, client)
    role_ids = sorted({role for item in memberships for role in item.role_ids})
    role_permissions = dict(
        zip(
            role_ids,
            await asyncio.gather(
                *[get_role_permissions(role_id, client) for role_id in role_ids]
            ),
            strict=True,
        )
    )
    return ProjectAccess(
        user_id=user_id,
        project_id=project_id,
        permissions_by_project={
            item.project_id: frozenset(
                permission
                for role_id in item.role_ids
                for permission in role_permissions[role_id]
            )
            for item in memberships
        },
        project_names={item.project_id: item.project_name for item in memberships},
    )
