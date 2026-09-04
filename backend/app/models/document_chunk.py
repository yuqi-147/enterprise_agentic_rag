"""父子检索所需的 Chunk 持久化模型。"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DocumentChunkRecord(Base):
    """parent 用于上下文，child 用于召回；两者均属于不可变版本。"""

    __tablename__ = "document_chunks"

    chunk_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "document_versions.version_id",
            name="fk_document_chunks_version_id_document_versions",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    element_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "document_elements.element_id",
            name="fk_document_chunks_element_id_document_elements",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    parent_chunk_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "document_chunks.chunk_id",
            name="fk_document_chunks_parent_chunk_id_document_chunks",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    # parent、child、document_summary、section_summary、table_row_group
    chunk_type: Mapped[str] = mapped_column(String(40), nullable=False)
    chunk_order: Mapped[int] = mapped_column(Integer, nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    heading_path: Mapped[list | None] = mapped_column(JSON, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    vector_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="pending"
    )
    embedding_model_version: Mapped[str | None] = mapped_column(
        String(100), nullable=True
    )
    extra_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_document_chunks_version_order", "version_id", "chunk_order"),
        Index("ix_document_chunks_parent", "parent_chunk_id"),
        Index(
            "ix_document_chunks_embedding_content_hash",
            "embedding_model_version",
            "normalized_content_hash",
        ),
    )
