"""Application exception hierarchy and global FastAPI exception handlers."""

from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger, request_id_ctx
from app.schemas.common import ErrorDetail, ErrorResponse

logger = get_logger("nexus.exceptions")


class NexusBaseError(Exception):
    """Base domain exception mapped to a consistent HTTP JSON error payload."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_code: str = "INTERNAL_ERROR",
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.details = details


HTTP_422_STATUS = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)


class ValidationError(NexusBaseError):
    """Raised when domain or input validation fails."""

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(
            message,
            status_code=HTTP_422_STATUS,
            error_code="VALIDATION_ERROR",
            details=details,
        )


class NotFoundError(NexusBaseError):
    """Raised when a requested resource does not exist."""

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="RESOURCE_NOT_FOUND",
            details=details,
        )


class ConflictError(NexusBaseError):
    """Raised on conflicting state transitions or duplicate resources."""

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_409_CONFLICT,
            error_code="CONFLICT",
            details=details,
        )


class AuthenticationError(NexusBaseError):
    """Raised when authentication credentials are missing or invalid."""

    def __init__(self, message: str = "Authentication required.", *, details: Any = None) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="UNAUTHORIZED",
            details=details,
        )


class AuthorizationError(NexusBaseError):
    """Raised when an authenticated principal lacks required permissions."""

    def __init__(self, message: str = "Insufficient permissions.", *, details: Any = None) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="FORBIDDEN",
            details=details,
        )


class ServiceUnavailableError(NexusBaseError):
    """Raised when a backing service or integration dependency is unavailable."""

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="SERVICE_UNAVAILABLE",
            details=details,
        )


def _build_error_response(
    request: Request,
    *,
    status_code: int,
    error_code: str,
    message: str,
    details: Any = None,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", request_id_ctx.get("-"))
    payload = ErrorResponse(
        request_id=request_id,
        timestamp=datetime.now(timezone.utc),
        path=str(request.url.path),
        error=ErrorDetail(
            code=error_code,
            message=message,
            details=details,
        ),
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
        headers={"X-Request-ID": request_id},
    )


def register_exception_handlers(app: FastAPI, *, debug: bool = False) -> None:
    """Attach global exception handlers to the FastAPI application."""

    @app.exception_handler(NexusBaseError)
    async def nexus_error_handler(request: Request, exc: NexusBaseError) -> JSONResponse:
        logger.warning(
            "Domain error handled: code=%s status=%s message=%s",
            exc.error_code,
            exc.status_code,
            exc.message,
        )
        return _build_error_response(
            request,
            status_code=exc.status_code,
            error_code=exc.error_code,
            message=exc.message,
            details=exc.details,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "field": ".".join(str(loc) for loc in err.get("loc", [])),
                "message": err.get("msg", "Invalid value"),
                "type": err.get("type", "value_error"),
            }
            for err in exc.errors()
        ]
        logger.warning("Request validation failed on %s: %s", request.url.path, errors)
        return _build_error_response(
            request,
            status_code=HTTP_422_STATUS,
            error_code="REQUEST_VALIDATION_ERROR",
            message="Input validation failed.",
            details=errors,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        logger.warning(
            "HTTP exception on %s: status=%s detail=%s",
            request.url.path,
            exc.status_code,
            exc.detail,
        )
        return _build_error_response(
            request,
            status_code=exc.status_code,
            error_code=f"HTTP_{exc.status_code}",
            message=str(exc.detail) if exc.detail else "HTTP error occurred.",
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception on %s: %s", request.url.path, exc)
        return _build_error_response(
            request,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            error_code="INTERNAL_SERVER_ERROR",
            message="An unexpected internal server error occurred.",
            details={"exception": str(exc)} if debug else None,
        )
