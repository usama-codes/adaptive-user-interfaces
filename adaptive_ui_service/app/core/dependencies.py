# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from adaptive_ui_service.app.core.config import settings
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.models.capability import Capability
from adaptive_ui_service.app.services import fast_path_service, option_catalogue
from adaptive_ui_service.app.services.action_service import EditRateLimiter
from adaptive_ui_service.app.services.component_library_service import ComponentLibrary


def get_retrieval_service(request: Request) -> fast_path_service.Retriever:
    return request.app.state.retrieval_service


def get_fast_path_service(request: Request) -> fast_path_service.FastPathService:
    return request.app.state.fast_path_service


def get_capabilities(request: Request) -> list[Capability]:
    return request.app.state.capabilities


def get_option_catalogue(request: Request) -> option_catalogue.CatalogueService:
    service = getattr(request.app.state, "option_catalogue", None)
    if service is None:
        service = option_catalogue.CatalogueService(option_catalogue.load_snapshot())
        request.app.state.option_catalogue = service
    return service


def get_component_library(request: Request) -> ComponentLibrary:
    retrieval_service = getattr(request.app.state, "retrieval_service", None)
    return ComponentLibrary(
        retrieval_service if hasattr(retrieval_service, "embed") else None,
        settings.embedding_model_name,
        settings.fast_path_threshold,
    )


def get_edit_limiter(request: Request) -> EditRateLimiter:
    limiter = getattr(request.app.state, "edit_limiter", None)
    if limiter is None:
        limiter = request.app.state.edit_limiter = EditRateLimiter(
            settings.edit_rate_limit
        )
    return limiter


def get_openproject_client(request: Request) -> OpenProjectClient:
    return request.app.state.openproject_client


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.db_sessionmaker() as session:
        yield session
