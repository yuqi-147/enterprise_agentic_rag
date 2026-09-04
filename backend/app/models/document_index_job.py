"""文档异步索引任务的持久化模型。"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DocumentIndexJobRecord(Base):
    """记录文档索引任务的进度、重试次数与失败原因。"""

    __tablename__ = "document_index_jobs"

    job_id: Mapped[str] = mapped_column(String(36), primary_key=True)

    document_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "documents.document_id",
            name="fk_document_index_jobs_document_id_documents",
            ondelete="CASCADE",
        ),
        nullable=False,
    )

    # 新版索引任务必须固定指向一次不可变上传，不能在 Worker 执行期间
    # 因 current_version_id 切换而误处理另一版本。旧任务迁移后允许为空。
    version_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "document_versions.version_id",
            name="fk_document_index_jobs_version_id_document_versions",
            ondelete="CASCADE",
        ),
        nullable=True,
        index=True,
    )

    # queued、running、succeeded、failed、cancelled
    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="queued",
    )

    # saving、parsing、splitting、embedding、vector_storing、staging、validating、activating
    stage: Mapped[str | None] = mapped_column(String(30), nullable=True)

    # 取值范围由服务层保证为 0～100。
    progress: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    # Celery 投递后写入；在接入 Celery 前允许为空。
    celery_task_id: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        unique=True,
    )

    retry_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index(
            "ix_document_index_jobs_document_created_at",
            "document_id",
            "created_at",
        ),
        Index(
            "ix_document_index_jobs_status_created_at",
            "status",
            "created_at",
        ),
        Index(
            "ix_document_index_jobs_version_created_at",
            "version_id",
            "created_at",
        ),
    )
