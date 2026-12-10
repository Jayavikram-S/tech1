"""JWT Authentication and user identity endpoints."""

from fastapi import APIRouter, Depends, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.models import User
from app.repositories.user_repository import UserRepository
from app.schemas.auth import LoginRequest, TokenResponse, UserRead, UserRegisterRequest
from app.schemas.common import ErrorResponse
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["Authentication"])


def get_auth_service(request: Request, db: Session = Depends(get_db)) -> AuthService:
    """Resolve AuthService wired with UserRepository and active Settings."""
    settings = getattr(request.app.state, "settings", None) or get_settings()
    return AuthService(user_repo=UserRepository(db), settings=settings)


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register Control Tower User",
    responses={
        409: {"model": ErrorResponse, "description": "User already exists"},
        422: {"model": ErrorResponse, "description": "Validation error"},
    },
)
async def register_user(
    payload: UserRegisterRequest,
    service: AuthService = Depends(get_auth_service),
) -> UserRead:
    """Register a new user account."""
    return service.register_user(payload)


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate with JSON Credentials",
    responses={401: {"model": ErrorResponse, "description": "Invalid credentials"}},
)
async def login(
    payload: LoginRequest,
    service: AuthService = Depends(get_auth_service),
) -> TokenResponse:
    """Authenticate and return a JWT bearer access token."""
    return service.authenticate(username=payload.username, password=payload.password)


@router.post(
    "/token",
    response_model=TokenResponse,
    summary="OAuth2 Password Token Endpoint (Swagger UI)",
    responses={401: {"model": ErrorResponse, "description": "Invalid credentials"}},
)
async def oauth_token(
    form_data: OAuth2PasswordRequestForm = Depends(),
    service: AuthService = Depends(get_auth_service),
) -> TokenResponse:
    """OAuth2 form-compatible token endpoint for Swagger Authorize dialog."""
    return service.authenticate(username=form_data.username, password=form_data.password)


@router.get(
    "/me",
    response_model=UserRead,
    summary="Retrieve Authenticated User Profile",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def read_current_user(current_user: User = Depends(get_current_user)) -> UserRead:
    """Return the currently authenticated user profile."""
    return current_user
