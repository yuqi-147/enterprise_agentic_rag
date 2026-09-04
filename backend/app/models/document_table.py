"""表格的结构化表示与可计算行数据。"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DocumentTableRecord(Base):
    __tablename__ = "document_tables"

    table_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "document_versions.version_id",
            name="fk_document_tables_version_id_document_versions",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    element_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "document_elements.element_id",
            name="fk_document_tables_element_id_document_elements",
            ondelete="CASCADE",
        ),
        nullable=False,
        unique=True,
    )
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    heading_path: Mapped[list | None] = mapped_column(JSON, nullable=True)
    html: Mapped[str | None] = mapped_column(Text, nullable=True)
    markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    table_data: Mapped[dict | list | None] = mapped_column(JSON, nullable=True)
    column_definitions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_document_tables_version_page", "version_id", "page_number"),
        Index("ix_document_tables_version_content_hash", "version_id", "content_hash"),
    )


class DocumentTableRowRecord(Base):
    __tablename__ = "document_table_rows"

    row_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    table_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "document_tables.table_id",
            name="fk_document_table_rows_table_id_document_tables",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    row_group: Mapped[int | None] = mapped_column(Integer, nullable=True)
    row_data: Mapped[dict] = mapped_column(JSON, nullable=False)
    row_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_document_table_rows_table_row", "table_id", "row_number"),
        Index("ix_document_table_rows_table_group", "table_id", "row_group"),
    )
