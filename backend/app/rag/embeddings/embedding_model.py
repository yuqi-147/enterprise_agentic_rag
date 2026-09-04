from functools import lru_cache
from collections.abc import Sequence
from hashlib import sha256
from http.client import RemoteDisconnected
from time import sleep

from langchain_community.embeddings import DashScopeEmbeddings
from langchain_core.embeddings import Embeddings
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.embedding_cache import EmbeddingCacheRecord


class BatchedDashScopeEmbeddings(Embeddings):
    """为 DashScope Embedding 增加稳定的批处理能力。"""

    def __init__(
        self,
        client: DashScopeEmbeddings,
        *,
        batch_size: int,
        max_retries: int = 3,
        retry_base_seconds: float = 1.0,
    ) -> None:
        self._client = client
        self._batch_size = batch_size
        self._max_retries = max_retries
        self._retry_base_seconds = retry_base_seconds

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """按接口上限分批请求，并按输入顺序合并向量结果。"""

        embeddings: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch: Sequence[str] = texts[start : start + self._batch_size]
            embeddings.extend(self._embed_batch_with_retry(list(batch)))

        return embeddings

    def embed_query(self, text: str) -> list[float]:
        """单条查询不需要拆分，直接交由 DashScope 客户端处理。"""

        return self._client.embed_query(text)

    def _embed_batch_with_retry(self, batch: list[str]) -> list[list[float]]:
        """仅重试可能恢复的上游连接故障，且不改变批次和输入顺序。"""

        for attempt in range(self._max_retries + 1):
            try:
                return self._client.embed_documents(batch)
            except Exception as error:
                if not _is_retryable_embedding_error(error) or attempt >= self._max_retries:
                    raise
                sleep(self._retry_base_seconds * (2 ** attempt))
        raise RuntimeError("Embedding 批处理重试流程异常结束")


def _is_retryable_embedding_error(error: Exception) -> bool:
    if isinstance(error, (ConnectionError, TimeoutError, RemoteDisconnected)):
        return True
    message = str(error).lower()
    return any(
        marker in message
        for marker in (
            "remote end closed connection",
            "connection reset",
            "connection refused",
            "connection aborted",
            "temporarily unavailable",
            "service unavailable",
            "rate limit",
            "too many requests",
            " 429",
            " 502",
            " 503",
            " 504",
            "timeout",
            "timed out",
        )
    )


class CachedEmbeddings(Embeddings):
    """将任意 Embeddings 包装为跨文档版本可复用的持久化缓存。"""

    def __init__(
        self,
        client: Embeddings,
        *,
        model_version: str,
        session_factory=SessionLocal,
    ) -> None:
        self._client = client
        self._model_version = model_version
        self._session_factory = session_factory

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        hashes = [_normalized_content_hash(text) for text in texts]
        unique_hashes = list(dict.fromkeys(hashes))
        session = self._session_factory()
        try:
            cached = {
                record.normalized_content_hash: [float(value) for value in record.vector]
                for record in session.scalars(
                    select(EmbeddingCacheRecord).where(
                        EmbeddingCacheRecord.embedding_model_version
                        == self._model_version,
                        EmbeddingCacheRecord.normalized_content_hash.in_(unique_hashes),
                    )
                )
            }
            missing_hashes = [item for item in unique_hashes if item not in cached]
            if missing_hashes:
                # 同一请求内的重复内容只向上游提交一次。
                first_text_by_hash = {
                    content_hash: next(
                        text
                        for text, item_hash in zip(texts, hashes)
                        if item_hash == content_hash
                    )
                    for content_hash in missing_hashes
                }
                vectors = self._client.embed_documents(
                    [first_text_by_hash[item] for item in missing_hashes]
                )
                cached.update(
                    {
                        content_hash: [float(value) for value in vector]
                        for content_hash, vector in zip(missing_hashes, vectors)
                    }
                )
                session.add_all(
                    [
                        EmbeddingCacheRecord(
                            embedding_model_version=self._model_version,
                            normalized_content_hash=content_hash,
                            vector=vector,
                            dimensions=len(vector),
                        )
                        for content_hash, vector in cached.items()
                        if content_hash in missing_hashes
                    ]
                )
                try:
                    session.commit()
                except IntegrityError:
                    # 多 Worker 同时首次遇到相同文本时，唯一键保证只保留一份。
                    # 当前请求已有同值向量，可安全继续，不需要重复调用上游模型。
                    session.rollback()
            return [cached[content_hash] for content_hash in hashes]
        finally:
            session.close()

    def embed_query(self, text: str) -> list[float]:
        # 查询向量不应写入文档内容缓存，避免用户问题污染可审计的知识库缓存。
        return self._client.embed_query(text)


def _normalized_content_hash(text: str) -> str:
    return sha256("".join(text.split()).casefold().encode("utf-8")).hexdigest()


@lru_cache
def get_embedding_model() -> BatchedDashScopeEmbeddings:
    settings = get_settings()

    if not settings.dashscope_api_key:
        raise ValueError("未配置 DASHSCOPE_API_KEY")

    client = DashScopeEmbeddings(
        model=settings.embedding_model_name,
        dashscope_api_key=settings.dashscope_api_key,
    )

    return BatchedDashScopeEmbeddings(
        client,
        batch_size=settings.embedding_batch_size,
        max_retries=settings.embedding_request_max_retries,
        retry_base_seconds=settings.embedding_request_retry_base_seconds,
    )


@lru_cache
def get_cached_embedding_model() -> CachedEmbeddings:
    settings = get_settings()
    return CachedEmbeddings(
        get_embedding_model(),
        model_version=settings.embedding_model_name,
    )
