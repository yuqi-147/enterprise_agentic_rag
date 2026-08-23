"""Safely rename a tenant across SQLite and Milvus.

Run this script while the FastAPI service is stopped, so uploads and deletes
cannot modify the same records during the migration.
"""

from __future__ import annotations

import argparse
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from pymilvus import MilvusClient
from sqlalchemy import func, select, update

from app.core.config import DATABASE_FILE, get_settings
from app.db.session import SessionLocal
from app.models.document import DocumentRecord
from app.models.document_permission import (
    DocumentDepartmentPermissionRecord,
)
from app.models.user import UserRecord


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Rename a tenant in SQLite and Milvus.",
    )
    parser.add_argument("--old", required=True, help="Current tenant ID")
    parser.add_argument("--new", required=True, help="New tenant ID")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Perform the migration. Without this flag, only inspect data.",
    )
    parser.add_argument(
        "--archive-existing-vectors-as",
        help=(
            "Move orphan vectors already using the new tenant ID to this "
            "archive tenant before migration"
        ),
    )
    return parser.parse_args()


def _escape_milvus_string(value: str) -> str:
    """Escape a value before placing it in a Milvus filter expression."""

    return value.replace("\\", "\\\\").replace('"', '\\"')


def _tenant_filter(tenant_id: str) -> str:
    return f'tenant_id == "{_escape_milvus_string(tenant_id)}"'


def _count_database_rows(tenant_id: str) -> dict[str, int]:
    with SessionLocal() as session:
        return {
            "users": session.scalar(
                select(func.count())
                .select_from(UserRecord)
                .where(UserRecord.tenant_id == tenant_id)
            )
            or 0,
            "documents": session.scalar(
                select(func.count())
                .select_from(DocumentRecord)
                .where(DocumentRecord.tenant_id == tenant_id)
            )
            or 0,
            "department_permissions": session.scalar(
                select(func.count())
                .select_from(DocumentDepartmentPermissionRecord)
                .where(
                    DocumentDepartmentPermissionRecord.tenant_id
                    == tenant_id
                )
            )
            or 0,
        }


def _vector_field_name(description: dict[str, Any]) -> str:
    """Find the collection's vector field without hard-coding its name."""

    for field in description.get("fields", []):
        raw_data_type = field.get("type")
        # PyMilvus DataType is an IntEnum in some versions, where str(value)
        # only returns its numeric value (for example, "101").
        data_type_name = str(
            getattr(raw_data_type, "name", raw_data_type)
        ).upper()
        if "VECTOR" in data_type_name:
            return str(field["name"])

    raise RuntimeError("Milvus collection does not contain a vector field")


def _read_tenant_vectors(
    client: MilvusClient,
    *,
    collection_name: str,
    tenant_id: str,
) -> list[dict[str, Any]]:
    """Read complete rows, including vectors needed for a safe upsert."""

    description = client.describe_collection(collection_name)
    vector_field = _vector_field_name(description)
    return client.query(
        collection_name=collection_name,
        filter=_tenant_filter(tenant_id),
        # Wildcard returns scalar and dynamic fields; vector must be named
        # explicitly because Milvus omits vector fields from wildcard output.
        output_fields=["*", vector_field],
        limit=16_384,
    )


def _upsert_in_batches(
    client: MilvusClient,
    *,
    collection_name: str,
    rows: list[dict[str, Any]],
    batch_size: int = 100,
) -> None:
    for start in range(0, len(rows), batch_size):
        client.upsert(
            collection_name=collection_name,
            data=rows[start : start + batch_size],
        )

    client.flush(collection_name=collection_name)


def _print_vector_summary(
    tenant_id: str,
    rows: list[dict[str, Any]],
) -> None:
    """Print document-level vector details for collision diagnosis."""

    documents: dict[str, dict[str, Any]] = {}
    for row in rows:
        document_id = str(row.get("document_id", "<missing>"))
        summary = documents.setdefault(
            document_id,
            {
                "filename": row.get("filename"),
                "chunks": 0,
            },
        )
        summary["chunks"] += 1

    for document_id, summary in documents.items():
        print(
            f"  {tenant_id}: document_id={document_id}, "
            f"filename={summary['filename']!r}, chunks={summary['chunks']}"
        )


def _rename_database_tenant(old: str, new: str) -> None:
    with SessionLocal() as session:
        try:
            session.execute(
                update(UserRecord)
                .where(UserRecord.tenant_id == old)
                .values(tenant_id=new)
            )
            session.execute(
                update(DocumentRecord)
                .where(DocumentRecord.tenant_id == old)
                .values(tenant_id=new)
            )
            session.execute(
                update(DocumentDepartmentPermissionRecord)
                .where(
                    DocumentDepartmentPermissionRecord.tenant_id == old
                )
                .values(tenant_id=new)
            )
            session.commit()
        except Exception:
            session.rollback()
            raise


def main() -> None:
    args = _parse_args()
    old = args.old.strip()
    new = args.new.strip()
    archive_tenant = (
        args.archive_existing_vectors_as.strip()
        if args.archive_existing_vectors_as
        else None
    )

    if not old or not new:
        raise ValueError("Tenant IDs cannot be empty")
    if old == new:
        raise ValueError("Old and new tenant IDs must be different")
    if archive_tenant in {old, new}:
        raise ValueError(
            "Archive tenant ID must differ from old and new tenant IDs"
        )

    old_db_counts = _count_database_rows(old)
    new_db_counts = _count_database_rows(new)

    print(f"Database rows for {old!r}: {old_db_counts}")
    print(f"Database rows for {new!r}: {new_db_counts}")

    if not any(old_db_counts.values()):
        raise RuntimeError(f"Tenant {old!r} does not exist in the database")
    if any(new_db_counts.values()):
        raise RuntimeError(
            f"Tenant {new!r} already has data; automatic merging is refused"
        )

    settings = get_settings()
    client = MilvusClient(uri=settings.milvus_uri)
    old_vector_rows = _read_tenant_vectors(
        client,
        collection_name=settings.milvus_collection,
        tenant_id=old,
    )
    new_vector_rows = _read_tenant_vectors(
        client,
        collection_name=settings.milvus_collection,
        tenant_id=new,
    )
    archive_vector_rows = (
        _read_tenant_vectors(
            client,
            collection_name=settings.milvus_collection,
            tenant_id=archive_tenant,
        )
        if archive_tenant
        else []
    )

    print(f"Milvus rows for {old!r}: {len(old_vector_rows)}")
    print(f"Milvus rows for {new!r}: {len(new_vector_rows)}")

    _print_vector_summary(old, old_vector_rows)
    _print_vector_summary(new, new_vector_rows)

    if new_vector_rows and not archive_tenant:
        raise RuntimeError(
            f"Tenant {new!r} already has vectors; provide "
            "--archive-existing-vectors-as to preserve them separately"
        )
    if archive_tenant:
        archive_db_counts = _count_database_rows(archive_tenant)
        print(
            f"Database rows for archive {archive_tenant!r}: "
            f"{archive_db_counts}"
        )
        print(
            f"Milvus rows for archive {archive_tenant!r}: "
            f"{len(archive_vector_rows)}"
        )
        if any(archive_db_counts.values()) or archive_vector_rows:
            raise RuntimeError(
                f"Archive tenant {archive_tenant!r} is not empty"
            )

    if not args.apply:
        print("Preflight check passed. Add --apply to perform the migration.")
        return

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = Path(f"{DATABASE_FILE}.{timestamp}.bak")
    shutil.copy2(DATABASE_FILE, backup_path)
    print(f"SQLite backup created: {backup_path}")

    migrated_rows = [dict(row, tenant_id=new) for row in old_vector_rows]
    archived_rows = [
        dict(row, tenant_id=archive_tenant)
        for row in new_vector_rows
    ]

    try:
        if archived_rows:
            _upsert_in_batches(
                client,
                collection_name=settings.milvus_collection,
                rows=archived_rows,
            )

            archived_check = _read_tenant_vectors(
                client,
                collection_name=settings.milvus_collection,
                tenant_id=archive_tenant,
            )
            if len(archived_check) != len(new_vector_rows):
                raise RuntimeError(
                    "Milvus archive verification failed"
                )

        if migrated_rows:
            _upsert_in_batches(
                client,
                collection_name=settings.milvus_collection,
                rows=migrated_rows,
            )

        remaining_old_rows = _read_tenant_vectors(
            client,
            collection_name=settings.milvus_collection,
            tenant_id=old,
        )
        migrated_new_rows = _read_tenant_vectors(
            client,
            collection_name=settings.milvus_collection,
            tenant_id=new,
        )

        if remaining_old_rows:
            raise RuntimeError(
                "Milvus still contains rows for the old tenant after upsert"
            )
        if len(migrated_new_rows) != len(old_vector_rows):
            raise RuntimeError(
                "Milvus verification failed: migrated vector count differs"
            )

        _rename_database_tenant(old, new)
    except Exception:
        # Re-upserting original rows restores their previous tenant IDs.
        if old_vector_rows:
            _upsert_in_batches(
                client,
                collection_name=settings.milvus_collection,
                rows=old_vector_rows,
            )
        if new_vector_rows:
            _upsert_in_batches(
                client,
                collection_name=settings.milvus_collection,
                rows=new_vector_rows,
            )
        raise

    print(f"Tenant renamed successfully: {old!r} -> {new!r}")
    print(f"Database rows now: {_count_database_rows(new)}")
    print(f"Milvus rows now: {len(migrated_new_rows)}")
    if archived_rows:
        print(
            f"Archived legacy Milvus rows: {len(archived_rows)} "
            f"under {archive_tenant!r}"
        )
    print("Existing JWTs remain valid because their subject is the user ID.")


if __name__ == "__main__":
    main()
