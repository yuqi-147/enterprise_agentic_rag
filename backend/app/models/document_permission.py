"""文档对指定协作部门开放的 ACL 记录。"""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DocumentDepartmentPermissionRecord(Base):
    """记录一份文档额外授权给了哪个部门。"""

    __tablename__ = "document_department_permissions"

    permission_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )
    document_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "documents.document_id",
            name="fk_document_permissions_document_id_documents",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    tenant_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    department_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    granted_by: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "users.user_id",
            name="fk_document_permissions_granted_by_users",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        UniqueConstraint(
            "document_id",
            "department_id",
            name="uq_document_permissions_document_department",
        ),
        Index(
            "ix_document_permissions_tenant_department",
            "tenant_id",
            "department_id",
        ),
    )
