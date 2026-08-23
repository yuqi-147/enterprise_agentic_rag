"""文档部门 ACL 的数据库访问。"""

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document_permission import (
    DocumentDepartmentPermissionRecord,
)


def add_document_department_permissions(
    session: Session,
    *,
    document_id: str,
    tenant_id: str,
    department_ids: list[str],
    granted_by: str,
) -> None:
    """批量新增文档的协作部门权限，事务由 Service 提交。"""

    for department_id in department_ids:
        session.add(
            DocumentDepartmentPermissionRecord(
                document_id=document_id,
                tenant_id=tenant_id,
                department_id=department_id,
                granted_by=granted_by,
            )
        )

    session.flush()


def get_document_permission_map(
    session: Session,
    *,
    document_ids: list[str],
) -> dict[str, list[str]]:
    """批量查询文档 ACL，避免文档列表出现 N+1 查询。"""

    if not document_ids:
        return {}

    statement = (
        select(
            DocumentDepartmentPermissionRecord.document_id,
            DocumentDepartmentPermissionRecord.department_id,
        )
        .where(
            DocumentDepartmentPermissionRecord.document_id.in_(
                document_ids
            )
        )
        .order_by(
            DocumentDepartmentPermissionRecord.department_id
        )
    )

    permission_map: defaultdict[str, list[str]] = defaultdict(list)

    for document_id, department_id in session.execute(statement):
        permission_map[document_id].append(department_id)

    return dict(permission_map)
