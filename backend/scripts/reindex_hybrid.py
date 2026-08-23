"""将已索引文档重建到 Dense + BM25 混合集合。

使用方式：
python -m scripts.reindex_hybrid
python -m scripts.reindex_hybrid --recreate

脚本只操作 MILVUS_HYBRID_COLLECTION,不会删除当前 Dense 集合。
"""

import argparse
from uuid import uuid4

from pymilvus import MilvusClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.document import DocumentRecord
from app.rag.loaders.document_loader import load_document
from app.rag.splitters.document_splitter import split_documents
from app.rag.vectorstores.milvus_store import get_hybrid_vector_store
from app.repositories.document_permission_repository import (
    get_document_permission_map,
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="将业务库中的已索引文档重建到混合检索集合",
    )
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="目标集合已存在时先删除并完整重建",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    settings = get_settings()
    target_collection = settings.milvus_hybrid_collection

    if target_collection == settings.milvus_collection:
        raise RuntimeError(
            "MILVUS_HYBRID_COLLECTION 不能与当前 Dense 集合相同，"
            "以免覆盖线上可用索引。"
        )

    client = MilvusClient(uri=settings.milvus_uri)
    if client.has_collection(target_collection):
        if not args.recreate:
            raise RuntimeError(
                f"目标集合 {target_collection} 已存在。"
                "确认需要完整重建后请增加 --recreate。"
            )

        # 只删除配置中明确指定的新版集合，不触碰当前 Dense 集合。
        client.drop_collection(target_collection)

    with SessionLocal() as session:
        records = list(
            session.scalars(
                select(DocumentRecord)
                .where(DocumentRecord.status == "indexed")
                .order_by(DocumentRecord.created_at)
            )
        )
        permission_map = get_document_permission_map(
            session,
            document_ids=[record.document_id for record in records],
        )

        if not records:
            print("没有需要重建的已索引文档。")
            return

        vector_store = get_hybrid_vector_store()
        indexed_documents = 0
        indexed_chunks = 0

        for record in records:
            source_path = settings.upload_dir / record.stored_filename
            if not source_path.is_file():
                raise FileNotFoundError(
                    f"文档原文件不存在：{source_path}"
                )

            chunks = split_documents(load_document(source_path))
            chunk_ids: list[str] = []

            for chunk in chunks:
                chunk_id = str(uuid4())
                chunk_ids.append(chunk_id)
                chunk.metadata.update(
                    {
                        "document_id": record.document_id,
                        "chunk_id": chunk_id,
                        "tenant_id": record.tenant_id,
                        "department_id": record.department_id,
                        "owner_id": record.owner_id,
                        "visibility": record.visibility,
                        "allowed_department_ids": permission_map.get(
                            record.document_id,
                            [],
                        ),
                        "filename": record.filename,
                    }
                )

            if chunks:
                vector_store.add_documents(
                    documents=chunks,
                    ids=chunk_ids,
                )

            indexed_documents += 1
            indexed_chunks += len(chunks)
            print(
                f"[{indexed_documents}/{len(records)}] "
                f"{record.filename}: {len(chunks)} chunks"
            )

    print(
        f"混合索引重建完成：collection={target_collection}, "
        f"documents={indexed_documents}, chunks={indexed_chunks}"
    )
    print("验证完成后，将 RETRIEVAL_MODE 设置为 hybrid 并重启后端。")


if __name__ == "__main__":
    main()
