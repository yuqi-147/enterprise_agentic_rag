from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
)
from sqlalchemy.orm import Session

from app.db.session import get_db_session
from app.schemas.auth import LoginRequest, TokenResponse
from app.services.auth_service import (
    InactiveUserError,
    InvalidCredentialsError,
    login,
)
from typing import Annotated

from app.api.dependencies.auth import get_current_user
from app.models.user import UserRecord
from app.schemas.auth import AuthenticatedUser

router = APIRouter(
    prefix="/auth",
    tags=["认证授权"],
)


@router.post(
    "/login",
    response_model=TokenResponse,
)
def login_endpoint(
    request: LoginRequest,
    session: Session = Depends(get_db_session),
) -> TokenResponse:
    """验证用户凭据并返回JWT。"""

    try:
        return login(session, request)

    except InvalidCredentialsError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(error),
            headers={
                "WWW-Authenticate": "Bearer",
            },
        ) from error

    except InactiveUserError as error:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(error),
        ) from error
        
@router.get(
    "/me",
    response_model=AuthenticatedUser,
)
def get_me(
    current_user: Annotated[
        UserRecord,
        Depends(get_current_user),
    ],
) -> AuthenticatedUser:
    """返回JWT对应的当前用户。"""

    return AuthenticatedUser(
        user_id=current_user.user_id,
        username=current_user.username,
        tenant_id=current_user.tenant_id,
        department_id=current_user.department_id,
        role=current_user.role,
    )