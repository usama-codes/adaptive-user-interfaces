# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services import fast_path_service


def get_retrieval_service(request: Request) -> fast_path_service.Retriever:
    return request.app.state.retrieval_service


def get_fast_path_service(request: Request) -> fast_path_service.FastPathService:
    return request.app.state.fast_path_service


def get_capabilities(request: Request) -> list[Capability]:
    return request.app.state.capabilities


def get_openproject_client(request: Request) -> OpenProjectClient:
    return request.app.state.openproject_client


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.db_sessionmaker() as session:
        yield session
