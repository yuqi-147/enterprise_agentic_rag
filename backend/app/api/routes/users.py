"""租户用户管理接口。"""

from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    status,
)
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.db.session import get_db_session
from app.models.user import UserRecord
from app.schemas.user import (
    UserCreateRequest,
    UserListResponse,
    UserResponse,
    UserStatusUpdateRequest,
)
from app.services.user_service import (
    DuplicateUserError,
    ManagedUserNotFoundError,
    UserStatusConflictError,
    create_tenant_user,
    get_tenant_user_list,
    update_tenant_user_status,
)


router = APIRouter(
    prefix="/users",
    tags=["用户管理"],
)


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_user_endpoint(
    request: UserCreateRequest,
    current_user: Annotated[
        UserRecord,
        Depends(require_roles("tenant_admin")),
    ],
    session: Annotated[
        Session,
        Depends(get_db_session),
    ],
) -> UserResponse:
    """由租户管理员在自己的租户内创建用户。"""

    try:
        return create_tenant_user(
            session,
            request=request,
            # 租户必须来自管理员身份，禁止请求体自行指定
            tenant_id=current_user.tenant_id,
        )

    except DuplicateUserError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error


@router.get(
    "",
    response_model=UserListResponse,
)
def list_users_endpoint(
    current_user: Annotated[
        UserRecord,
        Depends(require_roles("tenant_admin")),
    ],
    session: Annotated[
        Session,
        Depends(get_db_session),
    ],
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
) -> UserListResponse:
    """分页查询当前管理员所属租户中的用户。"""

    return get_tenant_user_list(
        session,
        tenant_id=current_user.tenant_id,
        offset=offset,
        limit=limit,
    )


@router.patch(
    "/{user_id}/status",
    response_model=UserResponse,
)
def update_user_status_endpoint(
    user_id: UUID,
    request: UserStatusUpdateRequest,
    current_user: Annotated[
        UserRecord,
        Depends(require_roles("tenant_admin")),
    ],
    session: Annotated[
        Session,
        Depends(get_db_session),
    ],
) -> UserResponse:
    """停用或重新启用当前租户中的用户。"""

    try:
        return update_tenant_user_status(
            session,
            request=request,
            target_user_id=str(user_id),
            current_user_id=current_user.user_id,
            tenant_id=current_user.tenant_id,
        )

    except ManagedUserNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error

    except UserStatusConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
