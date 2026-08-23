"""将本地 SQLite 的业务数据复制到已初始化的 PostgreSQL。

使用前提：
1. DATABASE_URL 已指向 PostgreSQL;
2. 已执行 ``alembic upgrade head`` 创建表结构；
3. SQLite 源库已经完成备份。

该脚本只迁移业务元数据，不会重新写入 Milvus 中已经存在的向量。
"""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.document import DocumentRecord
from app.models.document_permission import DocumentDepartmentPermissionRecord
from app.models.user import UserRecord


BACKEND_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = BACKEND_DIR / "data" / "enterprise_rag.db"


def _count(session: Session, model: type[object]) -> int:
    """返回一张业务表的记录数，用于迁移后的核对。"""

    return int(session.scalar(select(func.count()).select_from(model)) or 0)


def _copy_records(
    source: Session,
    target: Session,
    model: type[object],
) -> int:
    """按主键 merge 记录，因此重复执行不会制造重复数据。"""

    records = list(source.scalars(select(model)))
    for record in records:
        target.merge(record)
    return len(records)


def main() -> None:
    """执行 users → documents → ACL 的有序迁移。"""

    # 让 Windows 控制台正确显示中文迁移结果，不影响数据库编码。
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    source_path = (
        Path(sys.argv[1]).resolve()
        if len(sys.argv) > 1
        else DEFAULT_SOURCE
    )
    settings = get_settings()

    if not source_path.is_file():
        raise FileNotFoundError(f"未找到 SQLite 源库：{source_path}")

    if not settings.database_url.startswith("postgresql+"):
        raise ValueError(
            "DATABASE_URL 必须先指向 PostgreSQL，当前不会执行迁移。"
        )

    source_engine = create_engine(f"sqlite:///{source_path.as_posix()}")
    target_engine = create_engine(settings.database_url, pool_pre_ping=True)

    with Session(source_engine) as source, Session(target_engine) as target:
        # 先迁移被引用的 users，再迁移 documents，最后迁移协作部门 ACL。
        copied_users = _copy_records(source, target, UserRecord)
        copied_documents = _copy_records(source, target, DocumentRecord)
        copied_permissions = _copy_records(
            source,
            target,
            DocumentDepartmentPermissionRecord,
        )

        # 三类记录作为一个事务提交；任意错误都会回滚本次迁移。
        target.commit()

        print("迁移完成：")
        print(f"  users: {copied_users} -> {_count(target, UserRecord)}")
        print(
            "  documents: "
            f"{copied_documents} -> {_count(target, DocumentRecord)}"
        )
        print(
            "  document_department_permissions: "
            f"{copied_permissions} -> "
            f"{_count(target, DocumentDepartmentPermissionRecord)}"
        )


if __name__ == "__main__":
    main()
