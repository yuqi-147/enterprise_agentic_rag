"""当前登录用户的会话列表、历史和删除接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import get_current_user
from app.db.session import get_db_session
from app.models.user import UserRecord
from app.schemas.conversation import (
    ConversationDeleteResponse,
    ConversationHistoryResponse,
    ConversationListResponse,
)
from app.services.conversation_service import (
    ConversationNotFoundError,
    delete_conversation,
    get_conversation_history,
    get_conversation_list,
)


router = APIRouter(prefix="/conversations", tags=["会话记录"])


@router.get("", response_model=ConversationListResponse)
def list_conversations_endpoint(
    current_user: Annotated[UserRecord, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=30, ge=1, le=100),
) -> ConversationListResponse:
    """查看自己的历史会话，租户管理员也不能读取其他员工的私人会话。"""

    return get_conversation_list(
        session,
        user_id=current_user.user_id,
        offset=offset,
        limit=limit,
    )


@router.get(
    "/{conversation_id}",
    response_model=ConversationHistoryResponse,
)
def get_conversation_history_endpoint(
    conversation_id: str,
    current_user: Annotated[UserRecord, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
) -> ConversationHistoryResponse:
    """恢复当前用户指定会话的聊天气泡与来源信息。"""

    try:
        return get_conversation_history(
            session,
            conversation_id=conversation_id,
            user_id=current_user.user_id,
        )
    except ConversationNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error


@router.delete(
    "/{conversation_id}",
    response_model=ConversationDeleteResponse,
)
def delete_conversation_endpoint(
    conversation_id: str,
    current_user: Annotated[UserRecord, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
) -> ConversationDeleteResponse:
    """删除自己的产品侧历史记录；不影响任何知识库文档。"""

    try:
        return delete_conversation(
            session,
            conversation_id=conversation_id,
            user_id=current_user.user_id,
        )
    except ConversationNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
