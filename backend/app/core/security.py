from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from pwdlib import PasswordHash

from app.core.config import get_settings


# 使用pwdlib当前推荐的Argon2算法
password_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    """将明文密码转换为不可逆的安全哈希。"""

    if not password:
        raise ValueError("密码不能为空")

    return password_hasher.hash(password)


def verify_password(
    plain_password: str,
    password_hash: str,
) -> bool:
    """验证明文密码是否与数据库中的哈希匹配。"""

    return password_hasher.verify(
        plain_password,
        password_hash,
    )


def create_access_token(
    *,
    subject: str,
    expires_delta: timedelta | None = None,
) -> str:
    """创建带过期时间的JWT访问令牌。"""

    settings = get_settings()

    if not settings.jwt_secret_key:
        raise ValueError("未配置 JWT_SECRET_KEY")

    now = datetime.now(timezone.utc)
    expires_at = now + (
        expires_delta
        or timedelta(
            minutes=settings.access_token_expire_minutes
        )
    )

    payload = {
        # sub只保存用户ID，权限信息每次从数据库重新读取
        "sub": subject,
        "type": "access",
        "iat": now,
        "exp": expires_at,
    }

    return jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )


def decode_access_token(token: str) -> dict[str, Any]:
    """验证Token签名和过期时间，并返回载荷。"""

    settings = get_settings()

    if not settings.jwt_secret_key:
        raise ValueError("未配置 JWT_SECRET_KEY")

    return jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
    )