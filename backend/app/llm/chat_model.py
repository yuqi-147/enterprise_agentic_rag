from functools import lru_cache

from langchain_openai import ChatOpenAI

from app.core.config import get_settings


@lru_cache
def get_chat_model() -> ChatOpenAI:
    """创建并缓存项目统一使用的聊天模型。"""
    settings = get_settings()

    if not settings.llm_api_key:
        raise ValueError("未配置 LLM_API_KEY")

    if not settings.llm_base_url:
        raise ValueError("未配置 LLM_BASE_URL")

    if not settings.llm_model:
        raise ValueError("未配置 LLM_MODEL")

    return ChatOpenAI(
        # 使用阿里云百炼中的模型名称
        model=settings.llm_model,

        # 百炼提供的 OpenAI 兼容接口
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,

        # RAG 问答尽量保持答案稳定
        temperature=0.1,

        # 网络异常时自动重试
        max_retries=2,
        timeout=60,
        
        # RAG工具调用更重视稳定性和响应速度，暂时关闭深度思考
        extra_body={
        "enable_thinking": False,
},
    )