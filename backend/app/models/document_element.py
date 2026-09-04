"""版面解析后的统一内容元素。"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DocumentElementRecord(Base):
    """段落、标题、表格、图片等均以同一元素模型持久化。"""

    __tablename__ = "document_elements"

    element_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "document_versions.version_id",
            name="fk_document_elements_version_id_document_versions",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    parent_element_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "document_elements.element_id",
            name="fk_document_elements_parent_element_id_document_elements",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    # title、paragraph、table、image、caption、header、footer
    element_type: Mapped[str] = mapped_column(String(30), nullable=False)
    element_order: Mapped[int] = mapped_column(Integer, nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox: Mapped[list | None] = mapped_column(JSON, nullable=True)
    heading_path: Mapped[list | None] = mapped_column(JSON, nullable=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    parser_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    parser_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    parse_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    extra_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_document_elements_version_order", "version_id", "element_order"),
        Index("ix_document_elements_version_content_hash", "version_id", "content_hash"),
        Index("ix_document_elements_version_type", "version_id", "element_type"),
    )
