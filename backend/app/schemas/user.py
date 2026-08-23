"""用户管理接口的数据模型。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# 租户管理员可以通过管理接口分配的角色
AssignableRole = Literal[
    "employee",
    "uploader",
    "department_admin",
    "knowledge_admin",
]


class UserCreateRequest(BaseModel):
    """租户管理员创建用户时提交的数据。"""

    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)
    department_id: str = Field(min_length=1, max_length=100)
    role: AssignableRole = "employee"


class UserStatusUpdateRequest(BaseModel):
    """租户管理员启用或停用用户。"""

    is_active: bool


class UserResponse(BaseModel):
    """可安全返回给前端的用户信息，不包含密码哈希。"""

    model_config = ConfigDict(from_attributes=True)

    user_id: str
    username: str
    tenant_id: str
    department_id: str
    role: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class UserListResponse(BaseModel):
    """分页用户列表。"""

    items: list[UserResponse]
    total: int
    offset: int
    limit: int
