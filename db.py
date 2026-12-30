"""数据库模型与会话管理。"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from typing import Iterator

from sqlalchemy import create_engine, Column, Integer, String, Text, DateTime, ForeignKey, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker, Session

DATA_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("WX_DB_PATH", os.path.join(DATA_DIR, "wx_publish.db"))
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
    markdown_text = Column(Text, default="")
    cover_media_id = Column(Text, default="")
    cover_url = Column(Text, default="")
    tags = Column(Text, default="")  # 逗号分隔标签，用于本地检索
    wx_media_id = Column(Text, default="")
    status = Column(Integer, default=0)  # 0=草稿 1=已同步 2=已发布
    create_time = Column(DateTime, default=datetime.now)
    update_time = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class ArticleVersion(Base):
    """文章草稿历史版本：每篇保留最近 10 个版本，支持对比与回退。"""
    __tablename__ = "article_version"

    id = Column(Integer, primary_key=True, index=True)
    article_id = Column(Integer, ForeignKey("article.id"), nullable=False, index=True)
    version_no = Column(Integer, default=1)
    title = Column(Text, default="")
    author = Column(Text, default="")
    digest = Column(Text, default="")
    content = Column(Text, default="")
    markdown_text = Column(Text, default="")
    cover_media_id = Column(Text, default="")
    cover_url = Column(Text, default="")
    create_time = Column(DateTime, default=datetime.now)


class PublishTask(Base):
    __tablename__ = "publish_task"

    id = Column(Integer, primary_key=True, index=True)
    article_id = Column(Integer, ForeignKey("article.id"), nullable=True)
    bundle_id = Column(Integer, ForeignKey("news_bundle.id"), nullable=True)
    plan_time = Column(DateTime, nullable=False)
    actual_time = Column(DateTime, nullable=True)
    status = Column(Integer, default=0)  # 0=待执行 1=成功 2=失败
    wx_msg_id = Column(Text, default="")
    fail_reason = Column(Text, default="")
    retry_count = Column(Integer, default=0)  # 失败重试次数，最多重试 2 次
    read_count = Column(Integer, default=0)   # 图文阅读数（数据同步后写入）
    like_count = Column(Integer, default=0)   # 在看/点赞数
    share_count = Column(Integer, default=0)  # 分享数
    fav_count = Column(Integer, default=0)    # 收藏数
    create_time = Column(DateTime, default=datetime.now)


class NewsBundle(Base):
    """多图文消息组合：最多 8 条，items 为 JSON 数组，整体同步为一条微信图文素材。"""
    __tablename__ = "news_bundle"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(Text, default="")
    items_json = Column(Text, default="[]")
    wx_media_id = Column(Text, default="")
    status = Column(Integer, default=0)  # 0=草稿 1=已同步 2=已发布
    create_time = Column(DateTime, default=datetime.now)
    update_time = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class PlatformSync(Base):
    """跨平台发布状态记录：记录每篇图文在各平台的同步结果。"""
    __tablename__ = "platform_sync"

    id = Column(Integer, primary_key=True, index=True)
    article_id = Column(Integer, ForeignKey("article.id"), nullable=False, index=True)
    platform = Column(String(32), nullable=False)
    title = Column(Text, default="")
    content = Column(Text, default="")  # 适配后的内容
    status = Column(String(16), default="pending")  # pending/success/failed
    external_url = Column(Text, default="")
    message = Column(Text, default="")
    create_time = Column(DateTime, default=datetime.now)
    update_time = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class Template(Base):
    """自定义排版模板：styles 为 JSON 字典，键同 formatter.THEMES 的样式项。"""
    __tablename__ = "template"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String(64), unique=True, index=True, nullable=False)
    name = Column(String(128), nullable=False)
    desc = Column(Text, default="")
    accent = Column(String(64), default="#333333")
    base = Column(String(32), default="simple")  # 继承的基础主题
    styles_json = Column(Text, default="{}")
    create_time = Column(DateTime, default=datetime.now)
    update_time = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class Material(Base):
    """本地同步的微信永久图片素材列表。"""
    __tablename__ = "material"

    id = Column(Integer, primary_key=True, index=True)
    media_id = Column(String(256), unique=True, index=True)
    url = Column(Text, default="")
    name = Column(Text, default="")
    update_time = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class LocalImage(Base):
    """无 API 模式下的本地图片素材库（按 sha256 去重）。"""
    __tablename__ = "local_image"

    id = Column(Integer, primary_key=True, index=True)
    filename = Column(Text, default="")
    stored_name = Column(String(128), nullable=False)
    url = Column(Text, default="")
    sha256 = Column(String(64), unique=True, index=True, nullable=False)
    mime = Column(String(64), default="image/png")
    width = Column(Integer, default=0)
    height = Column(Integer, default=0)
    size = Column(Integer, default=0)
    create_time = Column(DateTime, default=datetime.now)


class ManualPublishTask(Base):
    """无 API 模式的手动发布计划与提醒。status: 0=待发布 1=已发布 2=已取消"""
    __tablename__ = "manual_publish_task"

    id = Column(Integer, primary_key=True, index=True)
    article_id = Column(Integer, ForeignKey("article.id"), nullable=True, index=True)
    title = Column(Text, default="")
    plan_time = Column(DateTime, nullable=False)
    remind_before = Column(Integer, default=15)  # 提前提醒分钟数
    status = Column(Integer, default=0)
    note = Column(Text, default="")
    published_url = Column(Text, default="")
    checklist_json = Column(Text, default="[]")
    actual_time = Column(DateTime, nullable=True)
    create_time = Column(DateTime, default=datetime.now)
    update_time = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class AppSetting(Base):
    """键值配置：能力模式、AI 接口配置等。"""
    __tablename__ = "app_setting"

    key = Column(String(64), primary_key=True)
    value = Column(Text, default="")
    update_time = Column(DateTime, default=datetime.now, onupdate=datetime.now)


def get_setting(db: Session, key: str, default: str = "") -> str:
    row = db.get(AppSetting, key)
    return row.value if row is not None and row.value is not None else default


def set_setting(db: Session, key: str, value: str) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value


Base.metadata.create_all(bind=engine)


def _migrate_columns() -> None:
    """为旧版数据库补齐新增字段，避免升级后启动报错。"""
    with engine.begin() as conn:
        cols = {c["name"] for c in inspect(conn).get_columns("publish_task")}
        if "retry_count" not in cols:
            conn.execute(text("ALTER TABLE publish_task ADD COLUMN retry_count INTEGER DEFAULT 0"))
        if "bundle_id" not in cols:
            conn.execute(text("ALTER TABLE publish_task ADD COLUMN bundle_id INTEGER"))
        for col in ("read_count", "like_count", "share_count", "fav_count"):
            if col not in cols:
                conn.execute(text(f"ALTER TABLE publish_task ADD COLUMN {col} INTEGER DEFAULT 0"))
    with engine.begin() as conn:
        for table in ("article", "article_version"):
            if table in inspect(conn).get_table_names():
                cols = {c["name"] for c in inspect(conn).get_columns(table)}
                if "markdown_text" not in cols:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN markdown_text TEXT DEFAULT ''"))
    with engine.begin() as conn:
        if "template" in inspect(conn).get_table_names():
            tcols = {c["name"] for c in inspect(conn).get_columns("template")}
            if "base" not in tcols:
                conn.execute(text("ALTER TABLE template ADD COLUMN base VARCHAR(32) DEFAULT 'simple'"))
        if "article" in inspect(conn).get_table_names():
            acols = {c["name"] for c in inspect(conn).get_columns("article")}
            if "tags" not in acols:
                conn.execute(text("ALTER TABLE article ADD COLUMN tags TEXT DEFAULT ''"))


_migrate_columns()


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
