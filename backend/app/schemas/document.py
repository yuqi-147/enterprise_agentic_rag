from typing import Literal
from pydantic import BaseModel, Field
from datetime import datetime
from pydantic import ConfigDict


class DocumentUploadResponse(BaseModel):
    document_id: str
    version_id: str | None = None
    version_number: int | None = None
    job_id: str | None = None
    filename: str
    content_type: str | None
    size: int
    # processing 表示请求已受理，索引由后台任务继续完成。
    status: Literal["uploaded", "processing", "indexed"]
    chunk_count: int = 0
    department_id: str
    visibility: Literal["department", "restricted", "internal"]
    allowed_department_ids: list[str] = Field(default_factory=list)
    
class DocumentListItem(BaseModel):
    """文档列表中的单条记录。"""

    document_id: str
    filename: str
    content_type: str | None
    size: int
    tenant_id: str
    department_id: str
    owner_id: str | None = None
    visibility: str
    allowed_department_ids: list[str] = Field(default_factory=list)
    status: str
    chunk_count: int
    error_message: str | None
    current_version_id: str | None = None
    # 当前用户是否有权管理（例如删除）这份文档。
    can_manage: bool = False
    created_at: datetime
    updated_at: datetime

    # 允许直接从SQLAlchemy ORM对象转换
    model_config = ConfigDict(from_attributes=True)


class DocumentListResponse(BaseModel):
    """分页文档列表。"""

    items: list[DocumentListItem]
    total: int
    offset: int
    limit: int


class DocumentVersionItem(BaseModel):
    """逻辑文档的一次不可变上传快照。"""

    version_id: str
    document_id: str
    version_number: int
    filename: str
    content_type: str | None
    size: int
    file_hash: str
    status: str
    parser_version: str | None
    embedding_model_version: str | None
    chunk_count: int
    total_page_count: int
    reused_page_count: int
    rebuild_page_count: int
    error_message: str | None
    activated_at: datetime | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class DocumentVersionListResponse(BaseModel):
    document_id: str
    current_version_id: str | None
    items: list[DocumentVersionItem]
    
class DocumentDeleteResponse(BaseModel):
    """文档删除结果。"""

    document_id: str
    status: Literal["deleted"]
