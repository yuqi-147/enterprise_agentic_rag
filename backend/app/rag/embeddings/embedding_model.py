from functools import lru_cache
from collections.abc import Sequence

from langchain_community.embeddings import DashScopeEmbeddings
from langchain_core.embeddings import Embeddings

from app.core.config import get_settings


class BatchedDashScopeEmbeddings(Embeddings):
    """为 DashScope Embedding 增加稳定的批处理能力。"""

    def __init__(
        self,
        client: DashScopeEmbeddings,
        *,
        batch_size: int,
    ) -> None:
        self._client = client
        self._batch_size = batch_size

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """按接口上限分批请求，并按输入顺序合并向量结果。"""

        embeddings: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch: Sequence[str] = texts[start : start + self._batch_size]
            embeddings.extend(self._client.embed_documents(list(batch)))

        return embeddings

    def embed_query(self, text: str) -> list[float]:
        """单条查询不需要拆分，直接交由 DashScope 客户端处理。"""

        return self._client.embed_query(text)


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
    )
