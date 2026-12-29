"""数据库模型与会话管理。"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Iterator

from sqlalchemy import create_engine, Column, Integer, String, Text, DateTime, ForeignKey, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker, Session

DB_PATH = os.environ.get("WX_DB_PATH", os.path.join(os.path.dirname(__file__), "wx_publish.db"))
engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False},
    future=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()


class WxConfig(Base):
    """单账号配置；app_secret 仅存密文，解密密钥来自环境变量或本地 key 文件。"""
    __tablename__ = "wx_config"

    id = Column(Integer, primary_key=True, default=1)
    app_id = Column(String(128), default="")
    app_secret_enc = Column(Text, default="")
    token = Column(Text, default="")
    token_expires_at = Column(DateTime, nullable=True)
    update_time = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class Article(Base):
    __tablename__ = "article"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(Text, default="")
    author = Column(Text, default="")
    digest = Column(Text, default="")
    content = Column(Text, default="")
    cover_media_id = Column(Text, default="")
    cover_url = Column(Text, default="")
    wx_media_id = Column(Text, default="")
    status = Column(Integer, default=0)  # 0=草稿 1=已同步 2=已发布
    create_time = Column(DateTime, default=datetime.now)
    update_time = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class PublishTask(Base):
    __tablename__ = "publish_task"

    id = Column(Integer, primary_key=True, index=True)
    article_id = Column(Integer, ForeignKey("article.id"), nullable=False)
    plan_time = Column(DateTime, nullable=False)
    actual_time = Column(DateTime, nullable=True)
    status = Column(Integer, default=0)  # 0=待执行 1=成功 2=失败
    wx_msg_id = Column(Text, default="")
    fail_reason = Column(Text, default="")
    retry_count = Column(Integer, default=0)  # 失败重试次数，最多重试 2 次
    create_time = Column(DateTime, default=datetime.now)


class Material(Base):
    """本地同步的微信永久图片素材列表。"""
    __tablename__ = "material"

    id = Column(Integer, primary_key=True, index=True)
    media_id = Column(String(256), unique=True, index=True)
    url = Column(Text, default="")
    name = Column(Text, default="")
    update_time = Column(DateTime, default=datetime.now, onupdate=datetime.now)


Base.metadata.create_all(bind=engine)


def _migrate_columns() -> None:
    """为旧版数据库补齐 v2 新增字段，避免升级后启动报错。"""
    with engine.begin() as conn:
        cols = {c["name"] for c in inspect(conn).get_columns("publish_task")}
        if "retry_count" not in cols:
            conn.execute(text("ALTER TABLE publish_task ADD COLUMN retry_count INTEGER DEFAULT 0"))


_migrate_columns()


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
