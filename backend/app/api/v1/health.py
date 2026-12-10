"""Health-check and readiness endpoints."""

from datetime import datetime, timezone
import time

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.database import validate_database_connection
from app.schemas.common import ErrorResponse
from app.schemas.health import HealthResponse

router = APIRouter(prefix="/health", tags=["Health"])


def _compute_uptime(request: Request) -> float:
    started_at = getattr(request.app.state, "started_at", None)
    if started_at is None:
        return 0.0
    return round(max(0.0, time.monotonic() - started_at), 3)


@router.get(
    "",
    response_model=HealthResponse,
    summary="Service Liveness Health Check",
    description="Returns service liveness status, active environment, version, and uptime.",
    responses={500: {"model": ErrorResponse, "description": "Internal Server Error"}},
)
async def health_check(request: Request) -> HealthResponse:
    """Return service liveness metadata."""
    settings = getattr(request.app.state, "settings", None) or get_settings()
    return HealthResponse(
        status="healthy",
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.ENVIRONMENT,
        timestamp=datetime.now(timezone.utc),
        uptime_seconds=_compute_uptime(request),
        checks={"api": "ok"},
    )


@router.get(
    "/ready",
    response_model=HealthResponse,
    summary="Service Readiness Check",
    description="Reports whether the API process and database connection are ready to serve traffic.",
    responses={503: {"model": HealthResponse, "description": "Database Unavailable"}},
)
async def readiness_check(request: Request) -> HealthResponse | JSONResponse:
    """Return readiness status for orchestrator and load-balancer probes."""
    settings = getattr(request.app.state, "settings", None) or get_settings()
    db_ok, _ = validate_database_connection(database_url=settings.DATABASE_URL)
    payload = HealthResponse(
        status="ready" if db_ok else "degraded",
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.ENVIRONMENT,
        timestamp=datetime.now(timezone.utc),
        uptime_seconds=_compute_uptime(request),
        checks={"api": "ok", "database": "ok" if db_ok else "unavailable"},
    )
    if not db_ok:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(mode="json"),
        )
    return payload
