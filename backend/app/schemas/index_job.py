"""异步文档索引任务的 API 数据结构。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


IndexJobStatus = Literal[
    "queued",
    "running",
    "succeeded",
    "failed",
    "cancelled",
]
IndexJobStage = Literal[
    "saving",
    "parsing",
    "splitting",
    "embedding",
    "vector_storing",
    "staging",
    "validating",
    "activating",
]


class DocumentIndexJobResponse(BaseModel):
    """前端轮询任务状态时使用的响应。"""

    model_config = ConfigDict(from_attributes=True)

    job_id: str
    document_id: str
    status: IndexJobStatus
    stage: IndexJobStage | None
    progress: int = Field(ge=0, le=100)
    retry_count: int = Field(ge=0)
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime
