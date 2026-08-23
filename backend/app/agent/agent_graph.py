"""
显式 LangGraph 企业 Agentic RAG 工作流的 Checkpointer 生命周期管理。

模型、工具和 Retriever 仍使用 LangChain 组件；核心流程改由 StateGraph 显式编排，
使查询改写、权限校验、工具路由、检索评估、有限重试和引用核验均可审计。
"""

from contextlib import AbstractAsyncContextManager, AbstractContextManager
from functools import lru_cache
from typing import Literal

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy.engine import URL, make_url

from app.agent.explicit_graph import build_explicit_agent_graph
from app.core.config import get_settings

# SQLite 本地开发或独立脚本中保留内存兜底；生产环境在 FastAPI 启动时切换为 PostgreSQL。
_memory_checkpointer = InMemorySaver()
_sync_checkpointer = _memory_checkpointer
_async_checkpointer = _memory_checkpointer

# PostgresSaver.from_conn_string 返回的是上下文管理器，必须在应用生命周期内保持打开。
_sync_checkpointer_context: AbstractContextManager[PostgresSaver] | None = None
_async_checkpointer_context: (
    AbstractAsyncContextManager[AsyncPostgresSaver] | None
) = None


def _get_checkpoint_database_url() -> str | None:
    """将 SQLAlchemy URL 转成 LangGraph/psycopg 可使用的 PostgreSQL URL。"""

    database_url = get_settings().database_url
    if not database_url.startswith("postgresql"):
        return None

    source_url = make_url(database_url)
    return URL.create(
        drivername="postgresql",
        username=source_url.username,
        password=source_url.password,
        host=source_url.host,
        port=source_url.port,
        database=source_url.database,
        query=source_url.query,
    ).render_as_string(hide_password=False)


def initialize_sync_checkpointer() -> None:
    """初始化普通 POST /chat 使用的同步 PostgreSQL Checkpointer。"""

    global _sync_checkpointer, _sync_checkpointer_context

    database_url = _get_checkpoint_database_url()
    if database_url is None or _sync_checkpointer_context is not None:
        return

    _sync_checkpointer_context = PostgresSaver.from_conn_string(database_url)
    _sync_checkpointer = _sync_checkpointer_context.__enter__()
    _sync_checkpointer.setup()
    # 让随后创建的 Agent 使用新的 Checkpointer，而不是启动前的内存实例。
    get_agent.cache_clear()


async def initialize_async_checkpointer() -> None:
    """初始化 SSE /chat/stream 使用的异步 PostgreSQL Checkpointer。"""

    global _async_checkpointer, _async_checkpointer_context

    database_url = _get_checkpoint_database_url()
    if database_url is None or _async_checkpointer_context is not None:
        return

    _async_checkpointer_context = AsyncPostgresSaver.from_conn_string(
        database_url
    )
    _async_checkpointer = await _async_checkpointer_context.__aenter__()
    await _async_checkpointer.setup()
    get_agent.cache_clear()


async def close_checkpointers() -> None:
    """应用关闭时释放数据库连接，并恢复内存兜底状态。"""

    global _sync_checkpointer, _async_checkpointer
    global _sync_checkpointer_context, _async_checkpointer_context

    get_agent.cache_clear()

    if _async_checkpointer_context is not None:
        await _async_checkpointer_context.__aexit__(None, None, None)
        _async_checkpointer_context = None

    if _sync_checkpointer_context is not None:
        _sync_checkpointer_context.__exit__(None, None, None)
        _sync_checkpointer_context = None

    _sync_checkpointer = _memory_checkpointer
    _async_checkpointer = _memory_checkpointer


@lru_cache
def get_agent(execution_mode: Literal["sync", "async"] = "sync"):
    """创建并缓存企业知识库的显式 StateGraph。"""

    checkpointer = (
        _async_checkpointer
        if execution_mode == "async"
        else _sync_checkpointer
    )

    return build_explicit_agent_graph(
        checkpointer=checkpointer,  # Checkpointer 会根据 thread_id 隔离多轮会话。
        execution_mode=execution_mode,
    )
