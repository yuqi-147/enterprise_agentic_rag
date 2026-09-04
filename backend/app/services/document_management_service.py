from sqlalchemy.orm import Session
from pathlib import Path
from app.repositories.document_repository import (
    DocumentListScope,
    count_documents,
    list_documents,
    delete_document as delete_document_record,
    get_document,
    list_document_versions_for_deletion,
    list_document_versions,
)
from app.repositories.document_permission_repository import (
    get_document_permission_map,
)
from app.schemas.document import (
    DocumentListItem,
    DocumentListResponse,
    DocumentVersionItem,
    DocumentVersionListResponse,
)
from app.rag.vectorstores.milvus_store import delete_document_vectors
from app.storage.object_storage import get_object_storage_for_upload_dir
from app.schemas.document import DocumentDeleteResponse

class DocumentNotFoundError(LookupError):
    """当前租户下不存在指定文档。"""


def get_document_version_history(
    session: Session,
    *,
    document_id: str,
    tenant_id: str,
    department_id: str | None,
) -> DocumentVersionListResponse:
    """返回可管理逻辑文档的不可变版本历史。"""

    record = get_document(session, document_id=document_id, tenant_id=tenant_id)
    if record is None or (
        department_id is not None and record.department_id != department_id
    ):
        raise DocumentNotFoundError("文档不存在或无权查看版本历史")

    return DocumentVersionListResponse(
        document_id=record.document_id,
        current_version_id=record.current_version_id,
        items=[
            DocumentVersionItem.model_validate(version)
            for version in list_document_versions(
                session,
                document_id=record.document_id,
            )
        ],
    )

def get_document_list(
    session: Session,
    *,
    tenant_id: str,
    department_id: str | None,
    scope: DocumentListScope,
    offset: int,
    limit: int,
) -> DocumentListResponse:
    """查询当前租户可管理或可访问的文档列表。"""

    records = list_documents(
        session,
        tenant_id=tenant_id,
        department_id=department_id,
        scope=scope,
        offset=offset,
        limit=limit,
    )

    total = count_documents(
        session,
        tenant_id=tenant_id,
        department_id=department_id,
        scope=scope,
    )

    permission_map = get_document_permission_map(
        session,
        document_ids=[record.document_id for record in records],
    )

    return DocumentListResponse(
        items=[
            DocumentListItem.model_validate(record).model_copy(
                update={
                    "allowed_department_ids": permission_map.get(
                        record.document_id,
                        [],
                    ),
                    "can_manage": (
                        department_id is None
                        or record.department_id == department_id
                    ),
                }
            )
            for record in records
        ],
        total=total,
        offset=offset,
        limit=limit,
    )
    
def remove_document(
    session: Session,
    *,
    document_id: str,
    tenant_id: str,
    department_id: str | None,
    upload_dir: Path,
) -> DocumentDeleteResponse:
    """删除文档向量、本地文件和数据库记录。"""

    record = get_document(
        session,
        document_id=document_id,
        tenant_id=tenant_id,
    )

    if record is None:
        # 不区分“不存在”和“属于其他租户”，避免泄露其他租户信息
        raise DocumentNotFoundError("文档不存在或无权删除")

    # 部门管理员只能删除归属于自己部门的文档。
    if (
        department_id is not None
        and record.department_id != department_id
    ):
        raise DocumentNotFoundError("文档不存在或无权删除")

    # document_id由服务端生成且路由会校验为UUID，可安全用于Milvus过滤
    delete_document_vectors(document_id=document_id)

    versions = list_document_versions_for_deletion(
        session,
        document_id=record.document_id,
    )
    storage = get_object_storage_for_upload_dir(upload_dir)
    for version in versions:
        if version.storage_uri is not None:
            storage.delete(version.storage_uri)
            continue

        # 迁移前的文件还没有 URI，继续按旧路径清理。
        upload_root = upload_dir.resolve()
        stored_file = (upload_root / version.stored_filename).resolve()
        if stored_file.parent != upload_root:
            raise ValueError("历史文档存储路径不安全")
        if stored_file.exists():
            stored_file.unlink()

    delete_document_record(session, record)
    session.commit()

    return DocumentDeleteResponse(
        document_id=document_id,
        status="deleted",
    )
