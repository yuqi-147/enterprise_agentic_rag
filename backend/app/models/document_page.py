"""文档版本的页面指纹，服务于增量解析判定。"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DocumentPageRecord(Base):
    """一次版本解析中的页面内容与版面指纹。"""

    __tablename__ = "document_pages"

    page_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "document_versions.version_id",
            name="fk_document_pages_version_id_document_versions",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    element_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parser_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        UniqueConstraint(
            "version_id", "page_number", name="uq_document_pages_version_number"
        ),
        Index("ix_document_pages_version_hash", "version_id", "content_hash"),
    )
