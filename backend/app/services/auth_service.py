from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    verify_password,
)
from app.repositories.user_repository import get_user_by_username
from app.schemas.auth import (
    AuthenticatedUser,
    LoginRequest,
    TokenResponse,
)


class InvalidCredentialsError(ValueError):
    """租户、用户名或密码不正确。"""


class InactiveUserError(ValueError):
    """用户已被停用。"""


def login(
    session: Session,
    request: LoginRequest,
) -> TokenResponse:
    """验证用户身份并签发JWT访问令牌。"""

    user = get_user_by_username(
        session,
        tenant_id=request.tenant_id,
        username=request.username,
    )

    # 用户不存在和密码错误使用相同提示，避免泄露账户是否存在
    if user is None:
        raise InvalidCredentialsError(
            "租户、用户名或密码不正确"
        )

    if not verify_password(
        request.password,
        user.password_hash,
    ):
        raise InvalidCredentialsError(
            "租户、用户名或密码不正确"
        )

    if not user.is_active:
        raise InactiveUserError("用户已被停用")

    settings = get_settings()

    access_token = create_access_token(
        # Token中只保存user_id，权限信息后续从数据库重新加载
        subject=user.user_id,
    )

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
        user=AuthenticatedUser(
            user_id=user.user_id,
            username=user.username,
            tenant_id=user.tenant_id,
            department_id=user.department_id,
            role=user.role,
        ),
    )