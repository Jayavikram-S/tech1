"""Shared Pydantic schemas used across API endpoints and error responses."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    """Structured error detail payload."""

    code: str = Field(..., examples=["RESOURCE_NOT_FOUND"])
    message: str = Field(..., examples=["Requested resource was not found."])
    details: Any = Field(default=None)


class ErrorResponse(BaseModel):
    """Standard API error response envelope."""

    request_id: str = Field(..., examples=["b4d7c12a8e414b88"])
    timestamp: datetime
    path: str = Field(..., examples=["/api/v1/health"])
    error: ErrorDetail
