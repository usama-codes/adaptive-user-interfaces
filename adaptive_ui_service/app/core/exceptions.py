# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from typing import Any

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from loguru import logger


class APIError(Exception):
    status_code = 500
    error_code = "INTERNAL_ERROR"
    default_message = "An unexpected error occurred"

    def __init__(
        self, message: str | None = None, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message or self.default_message)
        self.details = details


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


class UserSessionRequiredError(APIError):
    status_code = 401
    error_code = "USER_SESSION_REQUIRED"
    default_message = "Log in to OpenProject again to make this edit"


class ComponentNotFoundError(APIError):
    status_code = 404
    error_code = "COMPONENT_NOT_FOUND"
    default_message = "That component is no longer on the page; reload it"


class WorkPackageNotFoundError(APIError):
    status_code = 404
    error_code = "WORK_PACKAGE_NOT_FOUND"
    default_message = "That work package is not one this component can edit"


class ActionNotOfferedError(APIError):
    status_code = 422
    error_code = "ACTION_NOT_OFFERED"
    default_message = "This component does not offer that edit"


class ActionForbiddenError(APIError):
    status_code = 403
    error_code = "ACTION_FORBIDDEN"
    default_message = "You do not have permission to make this edit"


class EditConflictError(APIError):
    status_code = 409
    error_code = "EDIT_CONFLICT"
    default_message = "Someone else changed this work package; nothing was changed"


class EditRefusedError(APIError):
    status_code = 422
    error_code = "EDIT_REFUSED"
    default_message = "OpenProject refused this edit"


class EditUnconfirmedError(APIError):
    status_code = 502
    error_code = "EDIT_UNCONFIRMED"
    default_message = (
        "OpenProject did not answer, so the edit may or may not have been saved; "
        "reload to check"
    )


class EditNotFoundError(APIError):
    status_code = 404
    error_code = "EDIT_NOT_FOUND"
    default_message = "Edit not found"


class ConversationNotFoundError(APIError):
    status_code = 404
    error_code = "CONVERSATION_NOT_FOUND"
    default_message = "Conversation not found"


class ConversationFullError(APIError):
    status_code = 409
    error_code = "CONVERSATION_FULL"
    default_message = "This conversation is full; start a new one"


class EditNotReversibleError(APIError):
    status_code = 422
    error_code = "EDIT_NOT_REVERSIBLE"
    default_message = "This edit can't be undone"


class EditRateLimitError(APIError):
    status_code = 429
    error_code = "EDIT_RATE_LIMITED"
    default_message = "Too many edits at once; wait a moment and try again"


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
    error: dict[str, Any] = {"code": exc.error_code, "message": str(exc)}
    if exc.details is not None:
        error["details"] = exc.details
    return JSONResponse(status_code=exc.status_code, content={"error": error})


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
