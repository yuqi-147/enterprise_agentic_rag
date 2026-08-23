from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import (
    DeclarativeBase,
    Session,
    sessionmaker,
)

from app.core.config import get_settings


settings = get_settings()

# SQLite在线程池中使用时需要关闭同线程限制
connect_args = (
    {"check_same_thread": False}
    if settings.database_url.startswith("sqlite")
    else {}
)

engine = create_engine(
    settings.database_url,
    connect_args=connect_args,

    # 使用连接前先检查有效性，适用于后续切换PostgreSQL
    pool_pre_ping=True,
)

if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(
        dbapi_connection,
        connection_record,
    ) -> None:
        """SQLite默认关闭外键检查,连接建立时主动开启。"""

        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """所有SQLAlchemy ORM模型的基类。"""


def get_db_session() -> Generator[Session, None, None]:
    """为每次FastAPI请求提供独立的数据库会话。"""
    session = SessionLocal()

    try:
        yield session
    finally:
        session.close()