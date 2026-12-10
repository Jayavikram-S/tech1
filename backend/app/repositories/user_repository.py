"""Repository layer for User accounts."""

from datetime import datetime, timezone
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import User


class UserRepository:
    """Data-access operations for Control Tower users."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_id(self, user_id: uuid.UUID) -> User | None:
        return self.db.get(User, user_id)

    def get_by_username_or_email(self, identifier: str) -> User | None:
        cleaned = identifier.strip().lower()
        stmt = select(User).where(
            or_(
                func.lower(User.username) == cleaned,
                func.lower(User.email) == cleaned,
            )
        )
        return self.db.scalar(stmt)

    def exists_email_or_username(self, *, email: str, username: str) -> bool:
        stmt = select(User.id).where(
            or_(
                func.lower(User.email) == email.strip().lower(),
                func.lower(User.username) == username.strip().lower(),
            )
        )
        return self.db.scalar(stmt) is not None

    def count_users(self) -> int:
        return int(self.db.scalar(select(func.count(User.id))) or 0)

    def list_by_roles(self, roles: set[str]) -> list[User]:
        stmt = select(User).where(User.is_active.is_(True), User.role.in_(roles))
        return list(self.db.scalars(stmt).all())

    def create(
        self,
        *,
        email: str,
        username: str,
        full_name: str,
        hashed_password: str,
        role: str,
    ) -> User:
        user = User(
            email=email.strip().lower(),
            username=username.strip(),
            full_name=full_name.strip(),
            hashed_password=hashed_password,
            role=role,
            is_active=True,
        )
        self.db.add(user)
        self.db.flush()
        self.db.refresh(user)
        return user

    def update_last_login(self, user: User) -> User:
        user.last_login_at = datetime.now(timezone.utc)
        self.db.flush()
        self.db.refresh(user)
        return user
