"""User ORM model for authentication, ownership, and human-in-the-loop governance."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.governance import HumanApprovalRequest, Notification
    from app.models.workflow import Workflow


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Control Tower operator, delivery lead, or administrator account."""

    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_role_active", "role", "is_active"),
    )

    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(50), nullable=False, default="operator", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    workflows: Mapped[list["Workflow"]] = relationship(
        back_populates="created_by",
        passive_deletes=True,
    )
    requested_approvals: Mapped[list["HumanApprovalRequest"]] = relationship(
        back_populates="requested_by",
        foreign_keys="HumanApprovalRequest.requested_by_id",
        passive_deletes=True,
    )
    reviewed_approvals: Mapped[list["HumanApprovalRequest"]] = relationship(
        back_populates="reviewed_by",
        foreign_keys="HumanApprovalRequest.reviewed_by_id",
        passive_deletes=True,
    )
    notifications: Mapped[list["Notification"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
