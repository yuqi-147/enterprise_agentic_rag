from pydantic import BaseModel, Field


class KnowledgeSearchRequest(BaseModel):
    """知识库检索请求。"""

    query: str = Field(min_length=1, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)


class KnowledgeSearchResult(BaseModel):
    """单个检索结果，同时保留后续生成引用所需的元数据。"""

    content: str
    score: float
    document_id: str | None = None
    chunk_id: str | None = None
    filename: str | None = None
    page_number: int | None = None
    department_id: str | None = None
    visibility: str | None = None
    element_id: str | None = None
    chunk_type: str | None = None


class KnowledgeSearchResponse(BaseModel):
    """知识库检索响应。"""

    query: str
    total: int
    results: list[KnowledgeSearchResult]
