"""投递存量当前版本的 L1/L2 摘要回填任务。"""

from __future__ import annotations

import argparse

from app.core.config import get_settings
from app.tasks.maintenance_tasks import (
    backfill_current_version_hierarchical_summaries_task,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    task = backfill_current_version_hierarchical_summaries_task.apply_async(
        kwargs={"limit": args.limit, "force": args.force},
        queue=get_settings().celery_maintenance_queue,
    )
    print(f"已投递分层摘要回填任务：{task.id}")


if __name__ == "__main__":
    main()
