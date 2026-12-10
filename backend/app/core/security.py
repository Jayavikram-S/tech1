"""JWT token utilities, password hashing, and role-based FastAPI dependencies."""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

import bcrypt
from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import AuthenticationError, AuthorizationError, ServiceUnavailableError
from app.models import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False)

VALID_ROLES = frozenset({"admin", "delivery_lead", "operator", "viewer"})
CONTROL_ROLES = frozenset({"admin", "delivery_lead", "operator"})
APPROVER_ROLES = frozenset({"admin", "delivery_lead"})


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against its stored bcrypt hash."""
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except ValueError:
        return False


def _resolve_jwt_secret(settings: Settings) -> str:
    secret = settings.JWT_SECRET_KEY.get_secret_value() if settings.JWT_SECRET_KEY else ""
    if not secret:
        raise ServiceUnavailableError("JWT_SECRET_KEY is not configured.")
    return secret


def create_access_token(
    *,
    subject: str,
    role: str,
    username: str,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """Generate a signed JWT access token and return `(token, expires_in_seconds)`."""
    secret = _resolve_jwt_secret(settings)
    minutes = settings.ACCESS_TOKEN_EXPIRE_MINUTES
    delta = expires_delta if expires_delta is not None else timedelta(minutes=minutes)
    now = datetime.now(timezone.utc)
    exp = now + delta
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "username": username,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm=settings.JWT_ALGORITHM)
    return token, int(delta.total_seconds())


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    """Decode and validate a signed JWT access token."""
    secret = _resolve_jwt_secret(settings)
    try:
        payload = jwt.decode(token, secret, algorithms=[settings.JWT_ALGORITHM])
    except JWTError as exc:
        raise AuthenticationError("Invalid or expired authentication token.") from exc

    if not payload.get("sub"):
        raise AuthenticationError("Token missing subject claim.")
    return payload


def get_current_user(
    request: Request,
    token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Validate Bearer JWT and return the active authenticated User."""
    if not token:
        raise AuthenticationError("Authentication credentials were not provided.")

    settings = getattr(request.app.state, "settings", None) or get_settings()
    payload = decode_access_token(token, settings)
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise AuthenticationError("Invalid token subject identifier.") from exc

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("User account is inactive or does not exist.")
    return user


def require_roles(*allowed_roles: str) -> Callable[[User], User]:
    """Create a FastAPI dependency enforcing role membership on the authenticated User."""
    allowed = frozenset(allowed_roles)

    def _checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed:
            raise AuthorizationError(
                f"Role '{current_user.role}' is not authorized for this operation.",
                details={"required_roles": sorted(allowed), "current_role": current_user.role},
            )
        return current_user

    return _checker
