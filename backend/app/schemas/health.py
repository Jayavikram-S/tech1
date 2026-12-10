"""Health-check and service-readiness response schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Service liveness and readiness status payload."""

    status: Literal["healthy", "ready", "degraded"] = Field(..., examples=["healthy"])
    service: str = Field(..., examples=["NEXUS AI Control Tower"])
    version: str = Field(..., examples=["0.1.0"])
    environment: str = Field(..., examples=["development"])
    timestamp: datetime
    uptime_seconds: float = Field(..., ge=0.0, examples=[12.34])
    checks: dict[str, str] = Field(default_factory=dict, examples=[{"api": "ok"}])


class RootInfoResponse(BaseModel):
    """Root API discovery payload."""

    service: str
    version: str
    environment: str
    api_v1_prefix: str
    ws_v1_prefix: str
    docs_url: str
    redoc_url: str
    health_url: str
