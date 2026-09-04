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

    # 原文件与解析资产的存储。local 用于无 Docker 的本地开发，生产部署使用
    # MinIO/S3；数据库只保存稳定的 storage_uri，不保存机器上的绝对路径。
    object_storage_backend: Literal["local", "minio"] = "local"
    object_storage_bucket: str = "enterprise-rag-documents"
    object_storage_endpoint: str = "127.0.0.1:9000"
    object_storage_access_key: str = ""
    object_storage_secret_key: str = ""
    object_storage_secure: bool = False

    # OCR 是独立的 CPU 服务，避免 PaddleOCR 及其模型占用 API / 常规索引 Worker。
    # 留空时允许本地开发者直接在当前进程安装 PaddleOCR；生产 Compose 会设为 ocr 服务。
    ocr_service_url: str = ""
    ocr_request_timeout_seconds: int = Field(default=180, ge=10, le=900)
    # 原生文本 PDF 的内嵌图片是辅助资产；超过此阈值时仍保留图片，但不执行 OCR，
    # 防止海报、长截图等高像素图让小规格 OCR 容器反复重启。
    ocr_embedded_image_max_side: int = Field(default=4000, ge=512, le=12000)
    ocr_embedded_image_max_pixels: int = Field(default=12_000_000, ge=1_000_000, le=100_000_000)

    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = ""

    milvus_uri: str = ""
    milvus_collection: str = "enterprise_documents"
    milvus_hybrid_collection: str = "enterprise_documents_hybrid_v1"
    # 新版本先写入此集合完成校验，不能直接影响当前线上检索集合。
    milvus_staging_collection: str = "enterprise_documents_staging_v1"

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

    # 父子 Chunk：Child 仅用于召回，Parent 作为模型上下文。尺寸使用字符近似，
    # 需结合目标 Embedding/LLM Tokenizer 与评测集持续校准。
    parent_chunk_max_chars: int = Field(default=4800, ge=500, le=20000)
    child_chunk_size_chars: int = Field(default=900, ge=200, le=4000)
    child_chunk_overlap_chars: int = Field(default=120, ge=0, le=1000)
    retrieval_parent_neighbor_count: int = Field(default=1, ge=0, le=5)
    retrieval_parent_context_max_chars: int = Field(
        default=3200,
        ge=500,
        le=12000,
    )
    # 分层检索：L1 文档摘要 -> L2 章节摘要 -> L3 Child 证据。默认关闭，等待
    # 已有文档完成一次重建后再在生产环境灰度启用。
    retrieval_hierarchical_enabled: bool = False
    retrieval_hierarchical_document_candidates: int = Field(default=8, ge=1, le=50)
    retrieval_hierarchical_section_candidates: int = Field(default=16, ge=1, le=100)
    retrieval_document_summary_max_chars: int = Field(default=3600, ge=500, le=12000)
    retrieval_section_summary_max_chars: int = Field(default=1800, ge=300, le=8000)
    celery_hierarchical_backfill_limit: int = Field(default=100, ge=1, le=1000)
    table_row_group_size: int = Field(default=20, ge=10, le=30)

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
    # 单批请求遇到短暂网络故障时，先在当前批次内重试，避免整份文档任务反复从头执行。
    embedding_request_max_retries: int = Field(default=3, ge=0, le=8)
    embedding_request_retry_base_seconds: float = Field(default=1.0, ge=0.0, le=30.0)
    
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    
    tavily_api_key: str = ""
    
    # 开发环境使用 SQLite，生产环境可替换为 PostgreSQL
    database_url: str = DEFAULT_DATABASE_URL

    # 异步索引：本地开发默认连接本机 Redis；Docker 部署时改为 redis 服务名。
    redis_url: str = "redis://127.0.0.1:6379/0"
    celery_document_index_queue: str = "document_index"
    celery_maintenance_queue: str = "maintenance"
    celery_maintenance_cleanup_interval_hours: int = Field(
        default=24, ge=1, le=168
    )
    celery_maintenance_cleanup_limit: int = Field(default=200, ge=1, le=1000)
    # 事务 Outbox：上传提交后由 Beat 稳定扫描，API 的即时唤醒只是降低延迟，
    # 不承担可靠性职责。
    outbox_dispatch_interval_seconds: int = Field(default=10, ge=1, le=300)
    outbox_dispatch_batch_size: int = Field(default=50, ge=1, le=500)
    outbox_dispatch_lock_seconds: int = Field(default=120, ge=10, le=3600)
    outbox_dispatch_retry_base_seconds: int = Field(default=10, ge=1, le=3600)
    outbox_dispatch_retry_max_seconds: int = Field(default=300, ge=10, le=86400)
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
