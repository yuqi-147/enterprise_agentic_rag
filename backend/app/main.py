from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.agent.agent_graph import (
    close_checkpointers,
    initialize_async_checkpointer,
    initialize_sync_checkpointer,
)
from app.api.router import api_router
from app.api.routes.health import router as health_router
from app.core.config import get_settings

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    """在服务生命周期内维持 LangGraph PostgreSQL Checkpointer 连接。"""

    initialize_sync_checkpointer()
    try:
        await initialize_async_checkpointer()
    except Exception:
        await close_checkpointers()
        raise

    try:
        yield
    finally:
        await close_checkpointers()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan,
)

# 健康检查不加版本前缀
app.include_router(health_router)

# 业务接口统一添加 /api/v1
app.include_router(
    api_router,
    prefix=settings.api_v1_prefix, 
)
