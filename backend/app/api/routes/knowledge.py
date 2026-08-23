from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.dependencies.auth import get_current_user
from app.models.user import UserRecord
from app.schemas.retrieval import (
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
)
from app.services.knowledge_service import retrieve_knowledge


router = APIRouter(
    prefix="/knowledge",
    tags=["知识库检索"],
)


@router.post(
    "/search",
    response_model=KnowledgeSearchResponse,
)
def search_knowledge_endpoint(
    request: KnowledgeSearchRequest,
    current_user: Annotated[
        UserRecord,
        Depends(get_current_user),
    ],
) -> KnowledgeSearchResponse:
    """在当前用户的权限范围内检索企业知识库。"""

    # 使用同步路由，FastAPI 会在线程池中执行阻塞的 Embedding 和 Milvus 请求
    return retrieve_knowledge(
        request,
        # 检索权限来自 JWT 对应的数据库用户，不能由请求体伪造
        tenant_id=current_user.tenant_id,
        department_id=current_user.department_id,
    )
