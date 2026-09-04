from typing import Literal

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session
from app.models.document import DocumentRecord
from app.models.document_version import DocumentVersionRecord
from app.models.document_permission import (
    DocumentDepartmentPermissionRecord,
)


DocumentListScope = Literal["managed", "accessible"]


def _apply_document_scope(
    statement,
    *,
    tenant_id: str,
    department_id: str | None,
    scope: DocumentListScope,
):
    """为文档列表和统计应用完全相同的管理/访问范围。"""

    if department_id is None:
        # 租户管理员和知识库管理员可以管理租户内全部文档。
        return statement

    if scope == "managed":
        return statement.where(
            DocumentRecord.department_id == department_id
        )

    permission_exists = exists(
        select(1).where(
            DocumentDepartmentPermissionRecord.document_id
            == DocumentRecord.document_id,
            DocumentDepartmentPermissionRecord.tenant_id
            == tenant_id,
            DocumentDepartmentPermissionRecord.department_id
            == department_id,
        )
    )

    # 与 Milvus 检索权限保持一致：全公司、本部门、明确授权部门。
    return statement.where(
        or_(
            DocumentRecord.visibility == "internal",
            and_(
                DocumentRecord.visibility == "department",
                DocumentRecord.department_id == department_id,
            ),
            and_(
                DocumentRecord.visibility == "restricted",
                or_(
                    DocumentRecord.department_id == department_id,
                    permission_exists,
                ),
            ),
        )
    )


def find_duplicate_document(
    session: Session,
    *,
    tenant_id: str,
    file_hash: str,
) -> DocumentRecord | None:
    """查找同一租户中内容相同且未失败的文档。
    查找这个租户有没有上传过相同内容的文档"""

    statement = select(DocumentRecord).where(
        DocumentRecord.tenant_id == tenant_id,
        DocumentRecord.file_hash == file_hash,
        DocumentRecord.status != "failed",
    )

    return session.scalar(statement)


def add_document(
    session: Session,
    document: DocumentRecord,
) -> DocumentRecord:
    """新增文档记录.但是否提交事务由Service层决定。"""

    session.add(document)
    session.flush()                 #flush():事务尚未最终提交，可以提前获得数据库生成的 ID

    return document


def add_document_version(
    session: Session,
    version: DocumentVersionRecord,
) -> DocumentVersionRecord:
    """在当前事务中创建不可变的文档版本。"""

    session.add(version)
    session.flush()
    return version


def get_current_document_version(
    session: Session,
    *,
    document: DocumentRecord,
) -> DocumentVersionRecord | None:
    """读取逻辑文档当前版本；兼容尚未迁移完成的旧记录。"""

    if document.current_version_id is None:
        return None
    return session.get(DocumentVersionRecord, document.current_version_id)


def get_document_version(
    session: Session,
    *,
    document_id: str,
    version_id: str,
) -> DocumentVersionRecord | None:
    """读取属于指定逻辑文档的版本，避免仅凭 version_id 越权关联。"""

    statement = select(DocumentVersionRecord).where(
        DocumentVersionRecord.document_id == document_id,
        DocumentVersionRecord.version_id == version_id,
    )
    return session.scalar(statement)


def find_duplicate_document_version(
    session: Session,
    *,
    document_id: str,
    file_hash: str,
) -> DocumentVersionRecord | None:
    """同一逻辑文档内以内容哈希去重，历史版本也不可重复创建。"""

    statement = select(DocumentVersionRecord).where(
        DocumentVersionRecord.document_id == document_id,
        DocumentVersionRecord.file_hash == file_hash,
    )
    return session.scalar(statement)


def get_next_document_version_number(
    session: Session,
    *,
    document_id: str,
) -> int:
    """在同一文档范围内生成连续版本号。"""

    latest_number = session.scalar(
        select(func.max(DocumentVersionRecord.version_number)).where(
            DocumentVersionRecord.document_id == document_id
        )
    )
    return int(latest_number or 0) + 1


def list_document_versions(
    session: Session,
    *,
    document_id: str,
) -> list[DocumentVersionRecord]:
    """按版本号倒序返回历史，便于界面展示与审计。"""

    statement = (
        select(DocumentVersionRecord)
        .where(DocumentVersionRecord.document_id == document_id)
        .order_by(DocumentVersionRecord.version_number.desc())
    )
    return list(session.scalars(statement))


def list_document_versions_for_deletion(
    session: Session,
    *,
    document_id: str,
) -> list[DocumentVersionRecord]:
    """删除逻辑文档前列出全部版本，供清理原始对象。"""

    statement = select(DocumentVersionRecord).where(
        DocumentVersionRecord.document_id == document_id
    )
    return list(session.scalars(statement))


def get_document(
    session: Session,
    *,
    document_id: str,
    tenant_id: str,
) -> DocumentRecord | None:
    """根据文档ID和租户查询文档,防止跨租户访问。"""

    statement = select(DocumentRecord).where(
        DocumentRecord.document_id == document_id,
        DocumentRecord.tenant_id == tenant_id,
    )

    return session.scalar(statement)


def get_document_for_indexing(
    session: Session,
    *,
    document_id: str,
) -> DocumentRecord | None:
    """由可信后台任务按文档 ID 读取记录。

    此函数只供服务端 Worker 使用；面向用户的接口必须继续使用
    ``get_document`` 并附带 tenant_id，避免越权访问。
    """

    statement = select(DocumentRecord).where(
        DocumentRecord.document_id == document_id
    )
    return session.scalar(statement)


def list_documents(
    session: Session,
    *,
    tenant_id: str,
    department_id: str | None = None,
    scope: DocumentListScope = "managed",
    offset: int = 0,
    limit: int = 20,
) -> list[DocumentRecord]:
    """按创建时间倒序查询租户文档，可限制为归属部门。"""

    statement = select(DocumentRecord).where(
        DocumentRecord.tenant_id == tenant_id
    )

    statement = _apply_document_scope(
        statement,
        tenant_id=tenant_id,
        department_id=department_id,
        scope=scope,
    )

    statement = (
        statement
        .order_by(DocumentRecord.created_at.desc())
        .offset(offset)
        .limit(limit)
    )

    return list(session.scalars(statement))


def mark_document_indexed(
    document: DocumentRecord,
    *,
    chunk_count: int,
) -> None:
    """文档向量化成功后更新状态。"""

    document.status = "indexed"
    document.chunk_count = chunk_count
    document.error_message = None


def mark_document_failed(
    document: DocumentRecord,
    *,
    error_message: str,
) -> None:
    """文档处理失败后记录错误状态。"""

    document.status = "failed"
    document.error_message = error_message[:2000]


def delete_document(
    session: Session,
    document: DocumentRecord,
) -> None:
    """删除文档业务记录,提交事务由Service层控制。"""

    session.delete(document)
    
def count_documents(
    session: Session,
    *,
    tenant_id: str,
    department_id: str | None = None,
    scope: DocumentListScope = "managed",
) -> int:
    """统计租户文档总数，可限制为归属部门。"""

    statement = (
        select(func.count())
        .select_from(DocumentRecord)
        .where(DocumentRecord.tenant_id == tenant_id)
    )

    statement = _apply_document_scope(
        statement,
        tenant_id=tenant_id,
        department_id=department_id,
        scope=scope,
    )

    return session.scalar(statement) or 0
