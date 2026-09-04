"""add document version and unified content model

Revision ID: d4e6f8a1b2c3
Revises: b7d1e4a3c902
Create Date: 2026-08-25 00:00:00.000000
"""

from datetime import datetime, timezone
from typing import Sequence, Union
from uuid import NAMESPACE_URL, uuid5

from alembic import op
import sqlalchemy as sa


revision: str = "d4e6f8a1b2c3"
down_revision: Union[str, Sequence[str], None] = "b7d1e4a3c902"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """将既有一次上传记录回填为逻辑文档的 version 1。"""
    op.create_table(
        "document_versions",
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("stored_filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=True),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("file_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("parser_version", sa.String(length=100), nullable=True),
        sa.Column("embedding_model_version", sa.String(length=100), nullable=True),
        sa.Column("permission_snapshot", sa.JSON(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.document_id"],
            name="fk_document_versions_document_id_documents", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("version_id"),
        sa.UniqueConstraint("stored_filename"),
        sa.UniqueConstraint("document_id", "version_number", name="uq_document_versions_document_number"),
    )
    op.create_index("ix_document_versions_document_created", "document_versions", ["document_id", "created_at"])
    op.create_index("ix_document_versions_document_file_hash", "document_versions", ["document_id", "file_hash"])
    op.create_index("ix_document_versions_status_created", "document_versions", ["status", "created_at"])

    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(sa.Column("title", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("current_version_id", sa.String(length=36), nullable=True))
        batch_op.create_index("ix_documents_current_version_id", ["current_version_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_documents_current_version_id_document_versions",
            "document_versions", ["current_version_id"], ["version_id"], ondelete="SET NULL",
        )

    bind = op.get_bind()
    metadata = sa.MetaData()
    documents = sa.Table("documents", metadata, autoload_with=bind)
    versions = sa.Table("document_versions", metadata, autoload_with=bind)
    now = datetime.now(timezone.utc)
    for row in bind.execute(sa.select(documents)).mappings():
        version_id = str(uuid5(NAMESPACE_URL, f"document-version-1:{row['document_id']}"))
        legacy_status = row["status"]
        version_status = "active" if legacy_status == "indexed" else legacy_status
        bind.execute(
            versions.insert().values(
                version_id=version_id,
                document_id=row["document_id"],
                version_number=1,
                filename=row["filename"],
                stored_filename=row["stored_filename"],
                content_type=row["content_type"],
                size=row["size"],
                file_hash=row["file_hash"],
                status=version_status,
                chunk_count=row["chunk_count"],
                error_message=row["error_message"],
                activated_at=row["updated_at"] if legacy_status == "indexed" else None,
                created_at=row["created_at"] or now,
                updated_at=row["updated_at"] or now,
            )
        )
        bind.execute(
            documents.update()
            .where(documents.c.document_id == row["document_id"])
            .values(title=row["filename"], current_version_id=version_id)
        )

    op.create_table(
        "document_elements",
        sa.Column("element_id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("parent_element_id", sa.String(length=36), nullable=True),
        sa.Column("element_type", sa.String(length=30), nullable=False),
        sa.Column("element_order", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("bbox", sa.JSON(), nullable=True),
        sa.Column("heading_path", sa.JSON(), nullable=True),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("parser_name", sa.String(length=100), nullable=True),
        sa.Column("parser_version", sa.String(length=100), nullable=True),
        sa.Column("parse_confidence", sa.Float(), nullable=True),
        sa.Column("extra_metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["version_id"], ["document_versions.version_id"], name="fk_document_elements_version_id_document_versions", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_element_id"], ["document_elements.element_id"], name="fk_document_elements_parent_element_id_document_elements", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("element_id"),
    )
    op.create_index("ix_document_elements_version_order", "document_elements", ["version_id", "element_order"])
    op.create_index("ix_document_elements_version_content_hash", "document_elements", ["version_id", "content_hash"])
    op.create_index("ix_document_elements_version_type", "document_elements", ["version_id", "element_type"])

    op.create_table(
        "document_chunks",
        sa.Column("chunk_id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("element_id", sa.String(length=36), nullable=True),
        sa.Column("parent_chunk_id", sa.String(length=36), nullable=True),
        sa.Column("chunk_type", sa.String(length=40), nullable=False),
        sa.Column("chunk_order", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("heading_path", sa.JSON(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("normalized_content_hash", sa.String(length=64), nullable=False),
        sa.Column("vector_status", sa.String(length=30), nullable=False),
        sa.Column("embedding_model_version", sa.String(length=100), nullable=True),
        sa.Column("extra_metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["version_id"], ["document_versions.version_id"], name="fk_document_chunks_version_id_document_versions", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["element_id"], ["document_elements.element_id"], name="fk_document_chunks_element_id_document_elements", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["parent_chunk_id"], ["document_chunks.chunk_id"], name="fk_document_chunks_parent_chunk_id_document_chunks", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("chunk_id"),
    )
    op.create_index("ix_document_chunks_version_order", "document_chunks", ["version_id", "chunk_order"])
    op.create_index("ix_document_chunks_parent", "document_chunks", ["parent_chunk_id"])
    op.create_index("ix_document_chunks_embedding_content_hash", "document_chunks", ["embedding_model_version", "normalized_content_hash"])

    op.create_table(
        "document_assets",
        sa.Column("asset_id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("element_id", sa.String(length=36), nullable=True),
        sa.Column("asset_type", sa.String(length=30), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("bbox", sa.JSON(), nullable=True),
        sa.Column("storage_uri", sa.String(length=2048), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("ocr_text", sa.Text(), nullable=True),
        sa.Column("caption", sa.Text(), nullable=True),
        sa.Column("heading_path", sa.JSON(), nullable=True),
        sa.Column("vector_status", sa.String(length=30), nullable=False),
        sa.Column("extra_metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["version_id"], ["document_versions.version_id"], name="fk_document_assets_version_id_document_versions", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["element_id"], ["document_elements.element_id"], name="fk_document_assets_element_id_document_elements", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("asset_id"),
    )
    op.create_index("ix_document_assets_version_type", "document_assets", ["version_id", "asset_type"])
    op.create_index("ix_document_assets_version_content_hash", "document_assets", ["version_id", "content_hash"])

    op.create_table(
        "document_tables",
        sa.Column("table_id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("element_id", sa.String(length=36), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("heading_path", sa.JSON(), nullable=True),
        sa.Column("html", sa.Text(), nullable=True),
        sa.Column("markdown", sa.Text(), nullable=True),
        sa.Column("table_data", sa.JSON(), nullable=True),
        sa.Column("column_definitions", sa.JSON(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["version_id"], ["document_versions.version_id"], name="fk_document_tables_version_id_document_versions", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["element_id"], ["document_elements.element_id"], name="fk_document_tables_element_id_document_elements", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("table_id"),
        sa.UniqueConstraint("element_id"),
    )
    op.create_index("ix_document_tables_version_page", "document_tables", ["version_id", "page_number"])
    op.create_index("ix_document_tables_version_content_hash", "document_tables", ["version_id", "content_hash"])

    op.create_table(
        "document_table_rows",
        sa.Column("row_id", sa.String(length=36), nullable=False),
        sa.Column("table_id", sa.String(length=36), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("row_group", sa.Integer(), nullable=True),
        sa.Column("row_data", sa.JSON(), nullable=False),
        sa.Column("row_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["table_id"], ["document_tables.table_id"], name="fk_document_table_rows_table_id_document_tables", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("row_id"),
    )
    op.create_index("ix_document_table_rows_table_row", "document_table_rows", ["table_id", "row_number"])
    op.create_index("ix_document_table_rows_table_group", "document_table_rows", ["table_id", "row_group"])


def downgrade() -> None:
    op.drop_index("ix_document_table_rows_table_group", table_name="document_table_rows")
    op.drop_index("ix_document_table_rows_table_row", table_name="document_table_rows")
    op.drop_table("document_table_rows")
    op.drop_index("ix_document_tables_version_content_hash", table_name="document_tables")
    op.drop_index("ix_document_tables_version_page", table_name="document_tables")
    op.drop_table("document_tables")
    op.drop_index("ix_document_assets_version_content_hash", table_name="document_assets")
    op.drop_index("ix_document_assets_version_type", table_name="document_assets")
    op.drop_table("document_assets")
    op.drop_index("ix_document_chunks_embedding_content_hash", table_name="document_chunks")
    op.drop_index("ix_document_chunks_parent", table_name="document_chunks")
    op.drop_index("ix_document_chunks_version_order", table_name="document_chunks")
    op.drop_table("document_chunks")
    op.drop_index("ix_document_elements_version_type", table_name="document_elements")
    op.drop_index("ix_document_elements_version_content_hash", table_name="document_elements")
    op.drop_index("ix_document_elements_version_order", table_name="document_elements")
    op.drop_table("document_elements")

    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_constraint("fk_documents_current_version_id_document_versions", type_="foreignkey")
        batch_op.drop_index("ix_documents_current_version_id")
        batch_op.drop_column("current_version_id")
        batch_op.drop_column("title")

    op.drop_index("ix_document_versions_status_created", table_name="document_versions")
    op.drop_index("ix_document_versions_document_file_hash", table_name="document_versions")
    op.drop_index("ix_document_versions_document_created", table_name="document_versions")
    op.drop_table("document_versions")
