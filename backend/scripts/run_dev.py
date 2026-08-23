"""Windows 本地开发启动入口。

Psycopg 的 AsyncConnection 不支持 Windows 默认 ProactorEventLoop,
因此在启动 Uvicorn 前显式选择 Selector 事件循环;Linux 服务器不受影响。
"""

from __future__ import annotations

import asyncio
import sys

import uvicorn


def main() -> None:
    """以支持热重载的方式启动本地 FastAPI 服务。"""

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
        loop="asyncio",
    )


if __name__ == "__main__":
    main()
