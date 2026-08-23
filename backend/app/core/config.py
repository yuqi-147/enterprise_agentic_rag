from functools import lru_cache
from pathlib import Path

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# 始终读取 backend/.env，避免因启动目录不同导致配置丢失
BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_UPLOAD_DIR = (BACKEND_DIR / "data" / "uploads").resolve()
DATABASE_FILE = (BACKEND_DIR / "data" / "enterprise_rag.db").resolve()
DEFAULT_DATABASE_URL = f"sqlite:///{DATABASE_FILE.as_posix()}"
ENV_FILE = BACKEND_DIR / ".env"

class Settings(BaseSettings):
    app_name: str = "Enterprise Agentic RAG"
    app_version: str = "0.1.0"
    environment: str = "development"
    api_v1_prefix: str = "/api/v1"

    upload_dir: Path = DEFAULT_UPLOAD_DIR
    max_upload_size_mb: int = 20

    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = ""

    milvus_uri: str = ""
    milvus_collection: str = "enterprise_documents"
    milvus_hybrid_collection: str = "enterprise_documents_hybrid_v1"

    # dense 保持兼容当前集合；hybrid 使用 Dense + BM25 + RRF 新版集合。
    retrieval_mode: Literal["dense", "hybrid"] = "dense"

    # Agent 最终使用的知识片段数量。
    retrieval_top_k: int = Field(default=5, ge=1, le=20)

    # 先从 Milvus 扩大候选集，再执行阈值过滤和去重，避免直接截断优质片段。
    retrieval_candidate_multiplier: int = Field(default=4, ge=1, le=10)
    retrieval_candidate_limit: int = Field(default=80, ge=1, le=200)

    # 当前向量库使用 COSINE，相似度越高越相关；设为 -1 可关闭最低分过滤。
    retrieval_min_score: float = Field(default=0.35, ge=-1.0, le=1.0)

    # 控制单份文档占用的上下文数量，给跨文档证据保留空间。
    retrieval_max_chunks_per_document: int = Field(default=2, ge=1, le=20)

    # 内容相似度超过该值时视为近重复 Chunk；设为 1 只去除完全重复内容。
    retrieval_duplicate_threshold: float = Field(default=0.92, ge=0.0, le=1.0)

    # 混合检索参数：BM25 候选先做相对分过滤，再与 Dense 排名进行 RRF 融合。
    retrieval_rrf_k: int = Field(default=60, ge=1, le=200)
    retrieval_bm25_relative_threshold: float = Field(
        default=0.50,
        ge=0.0,
        le=1.0,
    )
    retrieval_hybrid_dense_floor: float = Field(default=0.25, ge=-1.0, le=1.0)
    retrieval_hybrid_min_score: float = Field(default=0.50, ge=0.0, le=1.0)

    # 精排：先从混合检索候选中取 Top N，再让模型同时比较“问题 + Chunk”。
    # 关闭时保留原有的 Dense / Hybrid 排序，方便做离线消融评测。
    retrieval_reranker_enabled: bool = True
    retrieval_reranker_candidates: int = Field(default=20, ge=1, le=100)
    retrieval_reranker_weight: float = Field(default=0.75, ge=0.0, le=1.0)
    retrieval_reranker_min_score: float = Field(default=0.20, ge=0.0, le=1.0)

    # 文档上下文压缩只改变提供给回答模型的文本，不修改 Chunk 身份或引用元数据。
    retrieval_context_compression_enabled: bool = True
    retrieval_context_max_chars_per_chunk: int = Field(default=900, ge=100, le=8000)

    # 长会话记忆：模型把较早消息压缩成摘要，查询改写只读取摘要与最近消息。
    conversation_memory_recent_messages: int = Field(default=6, ge=2, le=30)
    conversation_memory_summary_max_chars: int = Field(default=4000, ge=500, le=12000)

    # 显式工作流中用于判断内部检索证据是否可回答的最低最高分。
    agent_retrieval_confidence_threshold: float = Field(
        default=0.55,
        ge=0.0,
        le=1.0,
    )

    dashscope_api_key: str = ""
    embedding_model_name: str = "qwen3.7-text-embedding"
    # qwen3.7-text-embedding 单次 input.contents 最多支持 20 条文本。
    embedding_batch_size: int = Field(default=20, ge=1, le=20)
    
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    
    tavily_api_key: str = ""
    
    # 开发环境使用 SQLite，生产环境可替换为 PostgreSQL
    database_url: str = DEFAULT_DATABASE_URL

    # 异步索引：本地开发默认连接本机 Redis；Docker 部署时改为 redis 服务名。
    redis_url: str = "redis://127.0.0.1:6379/0"
    celery_document_index_queue: str = "document_index"
    celery_index_max_retries: int = Field(default=3, ge=0, le=10)
    celery_index_retry_base_seconds: int = Field(
        default=30,
        ge=1,
        le=3600,
    )
    
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    
    
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
