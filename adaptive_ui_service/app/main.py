# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from adaptive_ui_service.app.core import exceptions, logging_config
from adaptive_ui_service.app.core.config import settings
from adaptive_ui_service.app.core.database import create_engine, create_sessionmaker
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.models.retrieval import ScoredCapability
from adaptive_ui_service.app.routes.actions import router as actions_router
from adaptive_ui_service.app.routes.components import router as components_router
from adaptive_ui_service.app.routes.conversations import router as conversations_router
from adaptive_ui_service.app.routes.diffs import router as diffs_router
from adaptive_ui_service.app.routes.health import router as health_router
from adaptive_ui_service.app.routes.intent import router as intent_router
from adaptive_ui_service.app.routes.session import router as session_router
from adaptive_ui_service.app.routes.suggestions import router as suggestions_router
from adaptive_ui_service.app.services import fast_path_service, option_catalogue

__all__ = ["app", "create_app"]


class _EmptyRetriever:
    def retrieve(self, query: str, k: int = 5) -> list[ScoredCapability]:
        return []


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    capabilities = load_manifest()
    try:
        from adaptive_ui_service.app.services.retrieval_service import RetrievalService

        retrieval_service: fast_path_service.Retriever = (
            RetrievalService.from_artifacts(
                index_dir=settings.index_dir,
                capabilities=capabilities,
                model_name=settings.embedding_model_name,
            )
        )
    except exceptions.IndexNotFoundError:
        logger.warning(
            "Retrieval index not found; run `python -m scripts.build_index` "
            "to enable capability retrieval"
        )
        retrieval_service = RetrievalService.empty()
    except ModuleNotFoundError as exc:
        logger.warning(
            f"Retrieval dependency missing ({exc.name}); capability retrieval disabled"
        )
        retrieval_service = _EmptyRetriever()

    openproject_client = OpenProjectClient()
    db_engine = create_engine(settings.database_url)
    app.state.capabilities = capabilities
    app.state.retrieval_service = retrieval_service
    app.state.fast_path_service = fast_path_service.FastPathService.from_settings(
        retrieval_service,
        settings,
    )
    app.state.openproject_client = openproject_client
    app.state.option_catalogue = option_catalogue.CatalogueService(
        option_catalogue.load_snapshot()
    )
    app.state.db_sessionmaker = create_sessionmaker(db_engine)
    try:
        yield
    finally:
        await openproject_client.close()
        await db_engine.dispose()


def create_app() -> FastAPI:
    logging_config.configure_logging()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.openproject_origin],
        # Edits need the OpenProject login cookie (T7.4).
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )
    app.add_middleware(logging_config.RequestLoggingMiddleware)
    app.add_exception_handler(exceptions.APIError, exceptions.api_error_handler)
    app.add_exception_handler(HTTPException, exceptions.http_exception_handler)
    app.add_exception_handler(
        RequestValidationError, exceptions.validation_exception_handler
    )
    app.add_exception_handler(Exception, exceptions.unhandled_exception_handler)
    app.include_router(health_router)
    app.include_router(session_router)
    app.include_router(intent_router)
    app.include_router(components_router)
    app.include_router(actions_router)
    app.include_router(diffs_router)
    app.include_router(suggestions_router)
    app.include_router(conversations_router)

    return app


app = create_app()
