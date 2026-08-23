from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBearer,
)
from jwt.exceptions import InvalidTokenError
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.db.session import get_db_session
from app.models.user import UserRecord
from app.repositories.user_repository import get_user_by_id


# Swagger中显示Bearer Token认证入口
bearer_scheme = HTTPBearer(
    scheme_name="JWT Bearer",
    auto_error=False,
)


def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
    session: Annotated[
        Session,
        Depends(get_db_session),
    ],
) -> UserRecord:
    """解析JWT,并从数据库重新加载当前用户和权限。"""

    unauthorized_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效或已过期的访问令牌",
        headers={
            "WWW-Authenticate": "Bearer",
        },
    )

    if credentials is None:
        raise unauthorized_error

    try:
        payload = decode_access_token(
            credentials.credentials
        )

        if payload.get("type") != "access":
            raise unauthorized_error

        user_id = payload.get("sub")

        if not isinstance(user_id, str) or not user_id:
            raise unauthorized_error

    except InvalidTokenError as error:
        raise unauthorized_error from error

    user = get_user_by_id(
        session,
        user_id=user_id,
    )

    if user is None:
        raise unauthorized_error

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="用户已被停用",
        )

    return user


def require_roles(
    *allowed_roles: str,
) -> Callable:
    """创建RBAC角色校验依赖。"""

    def role_dependency(
        current_user: Annotated[
            UserRecord,
            Depends(get_current_user),
        ],
    ) -> UserRecord:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="当前用户没有执行该操作的权限",
            )

        return current_user

    return role_dependency