"""查看文档索引 Outbox 的投递健康度。"""

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.outbox_event import OutboxEventRecord


def main() -> None:
    settings = get_settings()
    session = SessionLocal()
    try:
        status_rows = session.execute(
            select(OutboxEventRecord.status, func.count())
            .group_by(OutboxEventRecord.status)
            .order_by(OutboxEventRecord.status)
        ).all()
        stale_before = datetime.now(timezone.utc) - timedelta(
            seconds=settings.outbox_dispatch_lock_seconds
        )
        stale_dispatching = session.scalar(
            select(func.count())
            .select_from(OutboxEventRecord)
            .where(
                OutboxEventRecord.status == "dispatching",
                OutboxEventRecord.locked_at <= stale_before,
            )
        )
        pending_due = session.scalar(
            select(func.count())
            .select_from(OutboxEventRecord)
            .where(
                OutboxEventRecord.status == "pending",
                OutboxEventRecord.available_at <= datetime.now(timezone.utc),
            )
        )
        print(
            json.dumps(
                {
                    "by_status": {status: count for status, count in status_rows},
                    "pending_due": pending_due or 0,
                    "stale_dispatching": stale_dispatching or 0,
                },
                ensure_ascii=False,
            )
        )
    finally:
        session.close()


if __name__ == "__main__":
    main()
