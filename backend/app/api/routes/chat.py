from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.dependencies.auth import get_current_user
from app.db.session import get_db_session
from app.models.user import UserRecord
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.chat_service import run_chat
from app.services.chat_stream_service import stream_chat

router = APIRouter(
    prefix="/chat",
    tags=["智能问答"],
)


@router.post(
    "",
    response_model=ChatResponse,
)
def chat_endpoint(
    request: ChatRequest,
    current_user: Annotated[
        UserRecord,
        Depends(get_current_user),
    ],
    session: Annotated[Session, Depends(get_db_session)],
) -> ChatResponse:
    """调用企业知识库 Agent 完成智能问答。"""

    # LLM、Embedding 和 Milvus 都是阻塞调用，因此使用同步路由
    return run_chat(
        request,
        user_id=current_user.user_id,
        tenant_id=current_user.tenant_id,
        department_id=current_user.department_id,
        session=session,
    )

@router.post("/stream")
async def stream_chat_endpoint(
    request: ChatRequest,
    current_user: Annotated[
        UserRecord,
        Depends(get_current_user),
    ],
) -> StreamingResponse:
    """通过 SSE 流式返回 Agent 执行过程和答案。"""

    return StreamingResponse(
        stream_chat(
            request,
            user_id=current_user.user_id,
            tenant_id=current_user.tenant_id,
            department_id=current_user.department_id,
        ),
        media_type="text/event-stream",
        headers={
            # 防止代理服务器缓存流式响应
            "Cache-Control": "no-cache",

            # 禁止 Nginx 缓冲 SSE
            "X-Accel-Buffering": "no",
        },
    )
