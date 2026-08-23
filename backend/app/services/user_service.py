"""用户管理业务逻辑。"""

from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.user import UserRecord
from app.repositories.user_repository import (
    add_user,
    count_active_tenant_admins,
    count_users,
    get_user_by_id_for_tenant,
    get_user_by_username,
    list_users as list_user_records,
)
from app.schemas.user import (
    UserCreateRequest,
    UserListResponse,
    UserResponse,
    UserStatusUpdateRequest,
)


class DuplicateUserError(ValueError):
    """同一租户中已经存在同名用户。"""


class ManagedUserNotFoundError(LookupError):
    """当前租户中不存在目标用户。"""


class UserStatusConflictError(ValueError):
    """用户状态修改会破坏租户管理规则。"""


def create_tenant_user(
    session: Session,
    *,
    request: UserCreateRequest,
    tenant_id: str,
) -> UserResponse:
    """在当前管理员所属租户中创建用户。"""

    existing_user = get_user_by_username(
        session,
        tenant_id=tenant_id,
        username=request.username,
    )

    if existing_user is not None:
        raise DuplicateUserError("当前租户中已经存在同名用户")

    user = UserRecord(
        user_id=str(uuid4()),
        username=request.username,
        # 数据库中只保存 Argon2 密码哈希
        password_hash=hash_password(request.password),
        # tenant_id 来自当前登录管理员，不能由请求体指定
        tenant_id=tenant_id,
        department_id=request.department_id,
        role=request.role,
        is_active=True,
    )

    try:
        add_user(session, user)
        session.commit()
        session.refresh(user)

    except IntegrityError as error:
        # 防止并发请求绕过前面的重复检查
        session.rollback()
        raise DuplicateUserError(
            "当前租户中已经存在同名用户"
        ) from error

    except Exception:
        session.rollback()
        raise

    return UserResponse.model_validate(user)


def get_tenant_user_list(
    session: Session,
    *,
    tenant_id: str,
    offset: int,
    limit: int,
) -> UserListResponse:
    """分页返回当前租户中的用户。"""

    records = list_user_records(
        session,
        tenant_id=tenant_id,
        offset=offset,
        limit=limit,
    )

    total = count_users(
        session,
        tenant_id=tenant_id,
    )

    return UserListResponse(
        items=[
            UserResponse.model_validate(record)
            for record in records
        ],
        total=total,
        offset=offset,
        limit=limit,
    )


def update_tenant_user_status(
    session: Session,
    *,
    request: UserStatusUpdateRequest,
    target_user_id: str,
    current_user_id: str,
    tenant_id: str,
) -> UserResponse:
    """启用或停用同租户用户，并保留历史归属和审计信息。"""

    target_user = get_user_by_id_for_tenant(
        session,
        user_id=target_user_id,
        tenant_id=tenant_id,
    )

    if target_user is None:
        raise ManagedUserNotFoundError("用户不存在")

    if target_user.user_id == current_user_id:
        raise UserStatusConflictError("不能修改自己的启用状态")

    if (
        target_user.role == "tenant_admin"
        and target_user.is_active
        and not request.is_active
        and count_active_tenant_admins(
            session,
            tenant_id=tenant_id,
        ) <= 1
    ):
        raise UserStatusConflictError(
            "不能停用租户中最后一个有效的租户管理员"
        )

    # 相同状态视为幂等成功，方便前端安全重试。
    if target_user.is_active == request.is_active:
        return UserResponse.model_validate(target_user)

    try:
        target_user.is_active = request.is_active
        session.commit()
        session.refresh(target_user)

    except Exception:
        session.rollback()
        raise

    return UserResponse.model_validate(target_user)
