from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

from adaptive_ui_service.app.core import dependencies, exceptions, logging_config
from adaptive_ui_service.app.core.config import settings
from adaptive_ui_service.app.core.openproject_client import OpenProjectClient
from adaptive_ui_service.app.models.capability import load_manifest
from adaptive_ui_service.app.models.retrieval import ScoredCapability
from adaptive_ui_service.app.routes.health import router as health_router
from adaptive_ui_service.app.routes.intent import router as intent_router
from adaptive_ui_service.app.routes.session import router as session_router
from adaptive_ui_service.app.services import fast_path_service

get_capabilities = dependencies.get_capabilities
get_fast_path_service = dependencies.get_fast_path_service
get_openproject_client = dependencies.get_openproject_client
get_retrieval_service = dependencies.get_retrieval_service

__all__ = [
    "app",
    "create_app",
    "get_capabilities",
    "get_fast_path_service",
    "get_openproject_client",
    "get_retrieval_service",
]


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
    app.state.capabilities = capabilities
    app.state.retrieval_service = retrieval_service
    app.state.fast_path_service = fast_path_service.FastPathService.from_settings(
        retrieval_service,
        settings,
    )
    app.state.openproject_client = openproject_client
    try:
        yield
    finally:
        await openproject_client.close()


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
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )
    app.add_middleware(logging_config.RequestLoggingMiddleware)
    app.add_exception_handler(exceptions.APIError, exceptions.api_error_handler)
    app.add_exception_handler(Exception, exceptions.unhandled_exception_handler)
    app.include_router(health_router)
    app.include_router(session_router)
    app.include_router(intent_router)

    @app.exception_handler(HTTPException)
    async def handle_http_exception(
        _request: Request,
        exception: HTTPException,
    ) -> JSONResponse:
        content = (
            exception.detail
            if isinstance(exception.detail, dict)
            else {
                "error": {
                    "code": "HTTP_ERROR",
                    "message": str(exception.detail),
                }
            }
        )

        return JSONResponse(
            status_code=exception.status_code,
            content=content,
            headers=exception.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_exception(
        _request: Request,
        exception: RequestValidationError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed",
                    "details": exception.errors(),
                }
            },
        )

    return app


app = create_app()
