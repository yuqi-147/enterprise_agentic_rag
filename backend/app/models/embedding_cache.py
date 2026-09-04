"""按模型版本和标准化内容哈希复用文本 Embedding。"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class EmbeddingCacheRecord(Base):
    """不依附具体文档版本的可复用向量缓存。"""

    __tablename__ = "embedding_cache"

    embedding_model_version: Mapped[str] = mapped_column(
        String(100), primary_key=True
    )
    normalized_content_hash: Mapped[str] = mapped_column(
        String(64), primary_key=True
    )
    vector: Mapped[list] = mapped_column(JSON, nullable=False)
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
