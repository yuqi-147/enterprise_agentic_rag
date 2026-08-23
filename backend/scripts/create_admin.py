from getpass import getpass
from uuid import uuid4

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.user import UserRecord
from app.repositories.user_repository import (
    add_user,
    get_user_by_username,
)


def main() -> None:
    """通过终端交互创建租户管理员。"""

    tenant_id = input("租户ID: ").strip()
    department_id = input("部门ID: ").strip()
    username = input("管理员用户名: ").strip()
    password = getpass("管理员密码: ")
    password_confirm = getpass("再次输入密码: ")

    if not tenant_id:
        raise ValueError("租户ID不能为空")

    if not department_id:
        raise ValueError("部门ID不能为空")

    if not username:
        raise ValueError("用户名不能为空")

    if len(password) < 8:
        raise ValueError("密码至少需要8个字符")

    if password != password_confirm:
        raise ValueError("两次输入的密码不一致")

    session = SessionLocal()

    try:
        existing_user = get_user_by_username(
            session,
            tenant_id=tenant_id,
            username=username,
        )

        if existing_user is not None:
            raise ValueError("该租户中已经存在同名用户")

        user = UserRecord(
            user_id=str(uuid4()),
            username=username,
            password_hash=hash_password(password),
            tenant_id=tenant_id,
            department_id=department_id,
            role="tenant_admin",
            is_active=True,
        )

        add_user(session, user)
        session.commit()

        print("管理员创建成功")
        print("user_id:", user.user_id)
        print("tenant_id:", user.tenant_id)
        print("username:", user.username)
        print("role:", user.role)

    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()