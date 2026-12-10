"""Pydantic schemas for JWT authentication and user profiles."""

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

UserRoleLiteral = Literal["admin", "delivery_lead", "operator", "viewer"]


class UserRegisterRequest(BaseModel):
    """Request payload to register a Control Tower user."""

    email: str = Field(
        ...,
        min_length=5,
        max_length=255,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
        examples=["alex.kim@nexus.local"],
    )
    username: str = Field(..., min_length=2, max_length=100, pattern=r"^[a-zA-Z0-9_.-]+$")
    full_name: str = Field(..., min_length=2, max_length=200)
    password: str = Field(..., min_length=8, max_length=128)
    role: UserRoleLiteral = "operator"


class LoginRequest(BaseModel):
    """JSON login credentials payload."""

    username: str = Field(..., min_length=2, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)


class UserRead(BaseModel):
    """Public user profile representation (never exposes password hashes)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    username: str
    full_name: str
    role: str
    is_active: bool
    last_login_at: datetime | None
    created_at: datetime


class TokenResponse(BaseModel):
    """JWT bearer token payload."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserRead
