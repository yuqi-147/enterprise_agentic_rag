from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from app.models.user import UserRecord


def get_user_by_id(
    session: Session,
    *,
    user_id: str,
) -> UserRecord | None:
    """根据用户ID查询用户。"""

    return session.get(UserRecord, user_id)


def get_user_by_id_for_tenant(
    session: Session,
    *,
    user_id: str,
    tenant_id: str,
) -> UserRecord | None:
    """按用户和租户查询，避免跨租户用户管理。"""

    statement = select(UserRecord).where(
        UserRecord.user_id == user_id,
        UserRecord.tenant_id == tenant_id,
    )

    return session.scalar(statement)


def get_user_by_username(
    session: Session,
    *,
    tenant_id: str,
    username: str,
) -> UserRecord | None:
    """在指定租户内查询用户名。"""

    statement = select(UserRecord).where(
        UserRecord.tenant_id == tenant_id,
        UserRecord.username == username,
    )

    return session.scalar(statement)

def list_users(
    session: Session,
    *,
    tenant_id: str,
    offset: int,
    limit: int,
) -> list[UserRecord]:
    """分页查询指定租户中的用户。"""

    statement = (
        select(UserRecord)
        # tenant_id 来自当前管理员身份，防止跨租户读取用户
        .where(UserRecord.tenant_id == tenant_id)
        .order_by(UserRecord.created_at.desc())
        .offset(offset)
        .limit(limit)
    )

    return list(session.scalars(statement))


def count_users(
    session: Session,
    *,
    tenant_id: str,
) -> int:
    """统计指定租户中的用户总数。"""

    statement = (
        select(func.count())
        .select_from(UserRecord)
        .where(UserRecord.tenant_id == tenant_id)
    )

    return int(session.scalar(statement) or 0)


def count_active_tenant_admins(
    session: Session,
    *,
    tenant_id: str,
) -> int:
    """统计租户中仍然有效的最高管理员。"""

    statement = (
        select(func.count())
        .select_from(UserRecord)
        .where(
            UserRecord.tenant_id == tenant_id,
            UserRecord.role == "tenant_admin",
            UserRecord.is_active.is_(True),
        )
    )

    return int(session.scalar(statement) or 0)


def list_tenant_department_ids(
    session: Session,
    *,
    tenant_id: str,
) -> list[str]:
    """返回租户中已有用户所属的部门，用于校验文档 ACL。"""

    statement = (
        select(distinct(UserRecord.department_id))
        .where(UserRecord.tenant_id == tenant_id)
        .order_by(UserRecord.department_id)
    )

    return list(session.scalars(statement))

def add_user(
    session: Session,
    user: UserRecord,
) -> UserRecord:
    """新增用户,事务提交由Service或脚本控制。"""

    session.add(user)
    session.flush()

    return user
