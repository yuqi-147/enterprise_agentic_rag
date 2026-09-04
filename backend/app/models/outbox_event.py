"""可靠异步投递使用的事务 Outbox 事件。"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class OutboxEventRecord(Base):
    """与业务数据同事务提交、由独立投递器发送到消息 Broker 的事件。"""

    __tablename__ = "outbox_events"

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(36), nullable=False)
    document_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "documents.document_id",
            name="fk_outbox_events_document_id_documents",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    job_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "document_index_jobs.job_id",
            name="fk_outbox_events_job_id_document_index_jobs",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)

    # awaiting_storage、pending、dispatching、published、cancelled
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    dispatch_attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    celery_task_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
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
        UniqueConstraint(
            "event_type",
            "aggregate_type",
            "aggregate_id",
            name="uq_outbox_events_event_aggregate",
        ),
        Index("ix_outbox_events_status_available", "status", "available_at"),
        Index("ix_outbox_events_document_created", "document_id", "created_at"),
        Index("ix_outbox_events_job", "job_id"),
    )
