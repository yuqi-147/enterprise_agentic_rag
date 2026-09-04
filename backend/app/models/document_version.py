"""逻辑文档的不可变版本快照。"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DocumentVersionRecord(Base):
    """一次上传对应一个版本；文件与解析产物均归属于该版本。"""

    __tablename__ = "document_versions"

    version_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    document_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "documents.document_id",
            name="fk_document_versions_document_id_documents",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)

    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(
        String(255), nullable=False, unique=True
    )
    # local:// 或 s3://bucket/key；历史记录允许为空并回退到 stored_filename。
    storage_uri: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    # pending、processing、staged、active、failed、archived
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="pending"
    )
    parser_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    embedding_model_version: Mapped[str | None] = mapped_column(
        String(100), nullable=True
    )
    # 激活时冻结逻辑文档的 ACL，供历史会话与审计还原。
    permission_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reused_page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rebuild_page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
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
        UniqueConstraint(
            "document_id", "version_number", name="uq_document_versions_document_number"
        ),
        Index("ix_document_versions_document_created", "document_id", "created_at"),
        Index("ix_document_versions_document_file_hash", "document_id", "file_hash"),
        Index("ix_document_versions_status_created", "status", "created_at"),
    )
