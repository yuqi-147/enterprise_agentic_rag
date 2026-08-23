from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    """多租户用户登录请求。"""

    tenant_id: str = Field(min_length=1, max_length=100)
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)


class AuthenticatedUser(BaseModel):
    """允许返回给客户端的用户信息。"""

    user_id: str
    username: str
    tenant_id: str
    department_id: str
    role: str


class TokenResponse(BaseModel):
    """登录成功响应。"""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: AuthenticatedUser