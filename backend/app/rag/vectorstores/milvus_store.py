from functools import lru_cache

from langchain_milvus import BM25BuiltInFunction, Milvus
from pymilvus import MilvusClient

from app.core.config import get_settings
from app.rag.embeddings.embedding_model import get_embedding_model


def _build_dense_store(*, collection_name: str, vector_field: str = "vector") -> Milvus:
    """创建单路 Dense Milvus Store；也可作为混合集合的 Dense 只读入口。"""

    settings = get_settings()
    return Milvus(
        embedding_function=get_embedding_model(),
        connection_args={
            "uri": settings.milvus_uri,
        },
        collection_name=collection_name,
        vector_field=vector_field,
        index_params={
            "index_type": "HNSW",
            "metric_type": "COSINE",
            "params": {
                "M": 16,
                "efConstruction": 64,
            },
        },
        search_params={
            "metric_type": "COSINE",
            "params": {
                "ef": 64,
            },
        },
        consistency_level="Bounded",
        enable_dynamic_field=True,
        drop_old=False,
    )


def _build_bm25_function() -> BM25BuiltInFunction:
    """创建适合中英文企业文档的 Milvus BM25 内置函数。"""

    return BM25BuiltInFunction(
        input_field_names="text",
        output_field_names="sparse",
        analyzer_params={"type": "chinese"},
    )


@lru_cache
def get_hybrid_vector_store() -> Milvus:
    """创建用于写入和混合检索的 Dense + BM25 双路向量库。"""

    settings = get_settings()

    return Milvus(
        embedding_function=get_embedding_model(),
        builtin_function=_build_bm25_function(),
        connection_args={
            "uri": settings.milvus_uri,
        },
        collection_name=settings.milvus_hybrid_collection,
        vector_field=["dense", "sparse"],
        index_params=[
            {
                "index_type": "HNSW",
                "metric_type": "COSINE",
                "params": {
                    "M": 16,
                    "efConstruction": 64,
                },
            },
            {
                "index_type": "AUTOINDEX",
                "metric_type": "BM25",
                "params": {},
            },
        ],
        search_params=[
            {
                "metric_type": "COSINE",
                "params": {
                    "ef": 64,
                },
            },
            {
                "metric_type": "BM25",
                "params": {},
            },
        ],
        consistency_level="Bounded",
        enable_dynamic_field=True,
        drop_old=False,
    )


@lru_cache
def get_hybrid_dense_search_store() -> Milvus:
    """只查询混合集合的 Dense 字段，保留可解释的余弦相似度。"""

    settings = get_settings()
    store = _build_dense_store(
        collection_name=settings.milvus_hybrid_collection,
        vector_field="dense",
    )

    # langchain-milvus 0.4.0 会把未参与当前搜索的 sparse 字段当作输出字段，
    # 但 Milvus 不允许直接返回稀疏向量，因此需从字段清单中显式排除。
    store.fields = [field for field in store.fields if field != "sparse"]
    return store


@lru_cache
def get_hybrid_bm25_search_store() -> Milvus:
    """只查询混合集合的 BM25 字段，供应用层执行可测试的 RRF。"""

    settings = get_settings()

    store = Milvus(
        embedding_function=None,
        builtin_function=_build_bm25_function(),
        connection_args={
            "uri": settings.milvus_uri,
        },
        collection_name=settings.milvus_hybrid_collection,
        vector_field="sparse",
        index_params={
            "index_type": "AUTOINDEX",
            "metric_type": "BM25",
            "params": {},
        },
        search_params={
            "metric_type": "BM25",
            "params": {},
        },
        consistency_level="Bounded",
        enable_dynamic_field=True,
        drop_old=False,
    )

    # BM25 查询不需要返回 1024 维 Dense 原始向量，减少网络传输和元数据体积。
    store.fields = [field for field in store.fields if field != "dense"]
    return store


@lru_cache
def get_vector_store() -> Milvus:
    """返回当前配置使用的文档写入与删除 Store。"""

    settings = get_settings()
    if settings.retrieval_mode == "hybrid":
        return get_hybrid_vector_store()

    return _build_dense_store(collection_name=settings.milvus_collection)


def delete_document_vectors(*, document_id: str) -> None:
    """从 Dense 备份集合和 Hybrid 活跃集合中同时删除文档 Chunk。"""

    settings = get_settings()
    client = MilvusClient(uri=settings.milvus_uri)

    # 迁移期间保留旧集合便于回滚，因此删除业务文档时两边都必须同步清理。
    for collection_name in {
        settings.milvus_collection,
        settings.milvus_hybrid_collection,
    }:
        if client.has_collection(collection_name):
            client.delete(
                collection_name=collection_name,
                filter=f'document_id == "{document_id}"',
            )
