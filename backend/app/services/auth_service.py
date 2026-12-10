"""Authentication service handling registration, password verification, and JWT issuance."""

from app.core.config import Settings
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import create_access_token, hash_password, verify_password
from app.models import User
from app.repositories.user_repository import UserRepository
from app.schemas.auth import TokenResponse, UserRead, UserRegisterRequest


class AuthService:
    """Handles user registration, credential validation, and JWT token issuance."""

    def __init__(self, user_repo: UserRepository, settings: Settings) -> None:
        self.repo = user_repo
        self.settings = settings

    def register_user(self, payload: UserRegisterRequest) -> User:
        """Register a new Control Tower user with bcrypt-hashed password."""
        if self.repo.exists_email_or_username(email=payload.email, username=payload.username):
            raise ConflictError(
                "A user with that email or username already exists.",
                details={"email": payload.email, "username": payload.username},
            )

        hashed = hash_password(payload.password)
        return self.repo.create(
            email=payload.email,
            username=payload.username,
            full_name=payload.full_name,
            hashed_password=hashed,
            role=payload.role,
        )

    def authenticate(self, *, username: str, password: str) -> TokenResponse:
        """Verify username/email + password and issue a signed JWT access token."""
        user = self.repo.get_by_username_or_email(username)
        if user is None or not verify_password(password, user.hashed_password):
            raise AuthenticationError("Invalid username or password.")
        if not user.is_active:
            raise AuthenticationError("User account is deactivated.")

        user = self.repo.update_last_login(user)
        token, expires_in = create_access_token(
            subject=str(user.id),
            role=user.role,
            username=user.username,
            settings=self.settings,
        )
        return TokenResponse(
            access_token=token,
            token_type="bearer",
            expires_in=expires_in,
            user=UserRead.model_validate(user),
        )
