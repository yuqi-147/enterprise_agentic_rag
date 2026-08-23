"""通过终端创建指定租户和部门的用户或管理员。"""

from getpass import getpass
from uuid import uuid4

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.user import UserRecord
from app.repositories.user_repository import (
    add_user,
    get_user_by_username,
)


ALLOWED_ROLES = {
    "employee",
    "uploader",
    "department_admin",
    "knowledge_admin",
}


def main() -> None:
    """交互式创建用户；租户管理员仍使用 create_admin 引导脚本。"""

    tenant_id = input("租户ID: ").strip()
    department_id = input("部门ID: ").strip()
    username = input("用户名: ").strip()
    role = input(
        "角色(employee/uploader/department_admin/knowledge_admin): "
    ).strip()
    password = getpass("密码: ")
    password_confirm = getpass("再次输入密码: ")

    if not tenant_id or not department_id or not username:
        raise ValueError("租户、部门和用户名不能为空")

    if role not in ALLOWED_ROLES:
        raise ValueError("不支持的用户角色")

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
            role=role,
            is_active=True,
        )

        add_user(session, user)
        session.commit()

        print("用户创建成功")
        print("user_id:", user.user_id)
        print("tenant_id:", user.tenant_id)
        print("department_id:", user.department_id)
        print("username:", user.username)
        print("role:", user.role)

    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()
