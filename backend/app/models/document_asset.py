"""从文档裁剪或衍生的图片、OCR 与视觉资产。"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DocumentAssetRecord(Base):
    __tablename__ = "document_assets"

    asset_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "document_versions.version_id",
            name="fk_document_assets_version_id_document_versions",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    element_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "document_elements.element_id",
            name="fk_document_assets_element_id_document_elements",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    asset_type: Mapped[str] = mapped_column(String(30), nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox: Mapped[list | None] = mapped_column(JSON, nullable=True)
    storage_uri: Mapped[str] = mapped_column(String(2048), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ocr_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    caption: Mapped[str | None] = mapped_column(Text, nullable=True)
    heading_path: Mapped[list | None] = mapped_column(JSON, nullable=True)
    vector_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="pending"
    )
    extra_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_document_assets_version_type", "version_id", "asset_type"),
        Index("ix_document_assets_version_content_hash", "version_id", "content_hash"),
    )
