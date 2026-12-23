# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from loguru import logger


class APIError(Exception):
    status_code = 500
    error_code = "INTERNAL_ERROR"
    default_message = "An unexpected error occurred"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.default_message)


class OpenProjectAuthError(APIError):
    status_code = 401
    error_code = "OPENPROJECT_AUTH_ERROR"
    default_message = "OpenProject authentication failed"


class UserAssertionError(APIError):
    status_code = 401
    error_code = "INVALID_USER_ASSERTION"
    default_message = "The widget's sign-in could not be verified"


class SessionNotFoundError(APIError):
    status_code = 401
    error_code = "SESSION_NOT_FOUND"
    default_message = "Session not found"


class ProjectRequiredError(APIError):
    status_code = 422
    error_code = "PROJECT_REQUIRED"
    default_message = "A project_id is required for this request"


class DiffRejectedError(APIError):
    status_code = 422
    error_code = "DIFF_REJECTED"
    default_message = "Proposed action rejected"


class DiffWriteConflictError(APIError):
    status_code = 409
    error_code = "DIFF_WRITE_CONFLICT"
    default_message = (
        "Another change to this project was saved at the same time; retry the request"
    )


class ProposalNotFoundError(APIError):
    status_code = 404
    error_code = "PROPOSAL_NOT_FOUND"
    default_message = "That component is no longer available; ask for it again"


class VersionNotFoundError(APIError):
    status_code = 404
    error_code = "VERSION_NOT_FOUND"
    default_message = "Version not found"


class VersionNotActiveError(APIError):
    status_code = 409
    error_code = "VERSION_NOT_ACTIVE"
    default_message = (
        "Only the active version can be rolled back; reload the current state"
    )


class IntentValidationError(APIError):
    status_code = 422
    error_code = "INTENT_VALIDATION_ERROR"
    default_message = "Intent validation failed"


class NormalizationError(APIError):
    status_code = 502
    error_code = "NORMALIZATION_ERROR"
    default_message = "Intent normalization failed"


class IndexNotFoundError(APIError):
    status_code = 503
    error_code = "RETRIEVAL_INDEX_NOT_FOUND"
    default_message = "The retrieval index has not been built"


class IndexStaleError(APIError):
    error_code = "RETRIEVAL_INDEX_STALE"
    default_message = "The retrieval index does not match the current manifest or model"


class OpenProjectAPIError(APIError):
    status_code = 502
    error_code = "OPENPROJECT_API_ERROR"

    def __init__(
        self, status_code: int, response_body: str, message: str | None = None
    ) -> None:
        self.upstream_status_code = status_code
        self.response_body = response_body
        super().__init__(message or "OpenProject API request failed")


async def api_error_handler(_: Request, exc: APIError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.error_code,
                "message": str(exc),
            }
        },
    )


async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
    content = (
        exc.detail
        if isinstance(exc.detail, dict)
        else {"error": {"code": "HTTP_ERROR", "message": str(exc.detail)}}
    )
    return JSONResponse(
        status_code=exc.status_code,
        content=content,
        headers=exc.headers,
    )


async def validation_exception_handler(
    _: Request, exc: RequestValidationError
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Request validation failed",
                "details": exc.errors(),
            }
        },
    )


async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    logger.opt(exception=exc).error("Unhandled exception")
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "INTERNAL_ERROR",
                "message": "An unexpected error occurred",
            }
        },
    )
