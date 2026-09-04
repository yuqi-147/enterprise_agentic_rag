"""查看当前版本的 L1/L2 摘要覆盖率。"""

from __future__ import annotations

import json

from app.db.session import SessionLocal
from app.services.version_maintenance_service import get_hierarchical_summary_coverage


def main() -> None:
    session = SessionLocal()
    try:
        coverage = get_hierarchical_summary_coverage(session)
    finally:
        session.close()
    print(json.dumps(coverage.__dict__, ensure_ascii=False))


if __name__ == "__main__":
    main()
