from datetime import datetime, timezone

from sqlalchemy import (
    DateTime,
    Index,
    Integer,
    String,
    Text,
    ForeignKey,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DocumentRecord(Base):
    """企业知识库文档的业务记录。"""

    __tablename__ = "documents"

    document_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )

    filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    # 磁盘中使用UUID文件名，避免重名覆盖
    stored_filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        unique=True,
    )

    content_type: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    size: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    # SHA-256摘要，用于检测相同文件内容
    file_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    
    # 上传该文档的用户；旧数据暂时允许为空
    owner_id: Mapped[str | None] = mapped_column(
    String(36),
    ForeignKey(
        "users.user_id",
        name="fk_documents_owner_id_users",
        ondelete="SET NULL",
    ),
    nullable=True,
    index=True,
)

    tenant_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    department_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    visibility: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="internal",
    )

    # uploading、processing、indexed、failed
    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="processing",
    )

    chunk_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        # 同一租户内通过哈希快速检查重复文档
        Index(
            "ix_documents_tenant_file_hash",
            "tenant_id",
            "file_hash",
        ),
        Index(
            "ix_documents_tenant_created_at",
            "tenant_id",
            "created_at",
        ),
    )