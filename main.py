"""个人公众号发布工具 - FastAPI 后端入口。"""
from __future__ import annotations

import os

# PyInstaller 单文件模式下避免 cryptography 加载 OpenSSL legacy provider 失败
os.environ.setdefault("CRYPTOGRAPHY_OPENSSL_NO_LEGACY", "1")

import html
import io
import re
import sys
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta

from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.date import DateTrigger
from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import asc
from sqlalchemy.orm import Session
from wechatpy.exceptions import WeChatException

from ai import generate_titles, polish_content, proofread, summarize
from db import Article, ArticleVersion, Material, NewsBundle, PlatformSync, PublishTask, SessionLocal, Template, engine, get_db
from formatter import STYLE_KEYS, THEMES, diff_paragraphs, markdown_to_wechat_html, optimize_html, smart_digest, theme_list
from cross_platform import ADAPTERS, adapt, list_platforms, push_webhook
from plugin import get_registry, load_plugins
from wx_client import config_status, get_wx_client, refresh_token, save_config, wx_error_text

# PyInstaller 单文件模式下静态资源位于解包临时目录 _MEIPASS
BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(BASE_DIR, "static")
os.makedirs(STATIC_DIR, exist_ok=True)

MAX_RETRY = 2  # 发布失败后自动重试 2 次
RETRY_DELAY_MINUTES = 2
MISFIRE_GRACE_TIME = 3600  # 错过 1 小时内自动补执行
MAX_VERSIONS = 10  # 每篇文章保留最近 10 个草稿版本

# 任务持久化到 SQLite，重启/宕机恢复后定时任务不丢失
scheduler = BackgroundScheduler(
    jobstores={"default": SQLAlchemyJobStore(engine=engine)},
    timezone="Asia/Shanghai",
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    load_plugins()
    if not scheduler.running:
        scheduler.start()
    restore_pending_tasks()
    try:
        yield
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)


app = FastAPI(title="个人公众号发布工具", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ===================== 请求模型 =====================
class ConfigIn(BaseModel):
    app_id: str = Field(..., min_length=1)
    app_secret: str | None = None


class ArticleIn(BaseModel):
    title: str = ""
    author: str = ""
    digest: str = ""
    content: str = ""
    cover_media_id: str = ""
    cover_url: str = ""


class PublishIn(BaseModel):
    article_id: int | None = None
    bundle_id: int | None = None
    plan_time: str | None = None  # YYYY-MM-DD HH:MM:SS，为空表示立即发布


class BundleItemIn(BaseModel):
    title: str = ""
    author: str = ""
    digest: str = ""
    content: str = ""
    cover_media_id: str = ""
    cover_url: str = ""


class BundleIn(BaseModel):
    title: str = ""
    items: list[BundleItemIn] = Field(default_factory=list, max_length=8)


class MaterialIn(BaseModel):
    media_id: str
    url: str = ""
    name: str = ""


class FormatIn(BaseModel):
    content: str = ""
    theme: str = "simple"


class AIIn(BaseModel):
    topic: str = ""
    content: str = ""
    n: int = 5
    limit: int = 120


class PlatformSyncIn(BaseModel):
    article_id: int
    platform: str
    webhook_url: str = ""


class TemplateIn(BaseModel):
    key: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(..., min_length=1, max_length=128)
    desc: str = ""
    accent: str = "#333333"
    base: str = "simple"
    styles: dict[str, str] = Field(default_factory=dict)


# ===================== 工具函数 =====================
def _dt_str(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ""


def _clean_error(text: str) -> str:
    """去掉错误消息中的异常类型前缀，让用户提示更友好。"""
    return re.sub(r"^(RuntimeError|WeChatClientException|WeChatException|Exception|ValueError|KeyError):\s*", "", text or "")


def _article_dict(a: Article, include_content: bool = False) -> dict:
    data = {
        "id": a.id,
        "title": a.title,
        "author": a.author,
        "digest": a.digest,
        "cover_media_id": a.cover_media_id,
        "cover_url": a.cover_url,
        "wx_media_id": a.wx_media_id,
        "status": a.status,
        "create_time": _dt_str(a.create_time),
        "update_time": _dt_str(a.update_time),
    }
    if include_content:
        data["content"] = a.content
    return data


def _task_dict(t: PublishTask, db: Session) -> dict:
    article = db.get(Article, t.article_id) if t.article_id else None
    bundle = db.get(NewsBundle, t.bundle_id) if t.bundle_id else None
    return {
        "id": t.id,
        "article_id": t.article_id,
        "bundle_id": t.bundle_id,
        "article_title": article.title if article else (bundle.title if bundle else ""),
        "plan_time": _dt_str(t.plan_time),
        "actual_time": _dt_str(t.actual_time),
        "status": t.status,
        "wx_msg_id": t.wx_msg_id,
        "fail_reason": t.fail_reason,
        "retry_count": t.retry_count or 0,
        "read_count": t.read_count or 0,
        "like_count": t.like_count or 0,
        "share_count": t.share_count or 0,
        "fav_count": t.fav_count or 0,
        "share_rate": round((t.share_count or 0) / (t.read_count or 1) * 100, 2) if t.read_count else 0,
        "create_time": _dt_str(t.create_time),
    }


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "").strip()


def _auto_digest(content: str, limit: int = 120) -> str:
    return smart_digest(content, limit)


def _snapshot_version(db: Session, article: Article) -> None:
    """保存文章草稿快照，超出 MAX_VERSIONS 时自动清理旧版本。"""
    last = (db.query(ArticleVersion)
            .filter(ArticleVersion.article_id == article.id)
            .order_by(ArticleVersion.version_no.desc()).first())
    db.add(ArticleVersion(
        article_id=article.id,
        version_no=(last.version_no + 1) if last else 1,
        title=article.title,
        author=article.author,
        digest=article.digest,
        content=article.content,
        cover_media_id=article.cover_media_id,
        cover_url=article.cover_url,
    ))
    versions = (db.query(ArticleVersion)
                .filter(ArticleVersion.article_id == article.id)
                .order_by(ArticleVersion.version_no.desc()).all())
    for old in versions[MAX_VERSIONS:]:
        db.delete(old)


def _version_dict(v: ArticleVersion) -> dict:
    return {
        "id": v.id, "article_id": v.article_id, "version_no": v.version_no,
        "title": v.title, "author": v.author, "digest": v.digest,
        "content": v.content, "cover_media_id": v.cover_media_id, "cover_url": v.cover_url,
        "create_time": _dt_str(v.create_time),
    }


def _replace_content_images(content: str, url_map: dict[str, str]) -> str:
    """把正文中的本地/临时图片地址替换为微信永久素材 URL。"""
    if not url_map:
        return content
    for old, new in url_map.items():
        if old and new and old != new:
            content = content.replace(old, new)
    return content


def _html_attr_values(content: str, attr: str) -> list[str]:
    return re.findall(rf"{attr}\s*=\s*['\"]([^'\"]+)['\"]", content or "", flags=re.IGNORECASE)


def _parse_plan_time(value: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    raise HTTPException(status_code=400, detail="发布时间格式应为 YYYY-MM-DD HH:MM:SS")


# ===================== 统一发布流程 =====================
def execute_publish(task_id: int) -> dict:
    """立即与定时发布共用的唯一执行入口，结果写入 publish_task，失败自动重试 2 次。"""
    with SessionLocal() as db:
        task = db.get(PublishTask, task_id)
        if not task:
            return {"task_id": task_id, "status": 2, "fail_reason": "发布任务不存在"}
        if task.status != 0:
            return {"task_id": task_id, "status": task.status, "fail_reason": "任务已执行"}

        article = db.get(Article, task.article_id) if task.article_id else None
        bundle = db.get(NewsBundle, task.bundle_id) if task.bundle_id else None
        # 发布前钩子（插件可返回 dict 阻止发布）
        hook_ctx = {
            "task_id": task.id, "article_id": task.article_id, "bundle_id": task.bundle_id,
            "article_title": article.title if article else (bundle.title if bundle else ""),
        }
        for hook in get_registry().before_hooks:
            try:
                decision = hook(hook_ctx)
                if isinstance(decision, dict) and decision.get("block"):
                    task.fail_reason = f"插件拦截：{decision.get('reason', '未知原因')}"
                    task.status = 2
                    task.actual_time = datetime.now()
                    db.commit()
                    return {"task_id": task.id, "status": 2, "fail_reason": task.fail_reason}
            except Exception as exc:
                print(f"[plugin] publish_before 钩子异常: {exc}")

        try:
            if bundle is not None:
                if not bundle.wx_media_id:
                    raise RuntimeError("多图文素材未同步到微信")
                media_id = bundle.wx_media_id
            elif article is not None:
                if not article.wx_media_id:
                    raise RuntimeError("图文素材未同步到微信")
                media_id = article.wx_media_id
            else:
                raise RuntimeError("图文不存在")
            client = get_wx_client(db)
            result = client.message.send_mass_article(None, media_id, is_to_all=True)
            msg_id = str(result.get("msg_id") or "")
            if not msg_id:
                raise RuntimeError(f"微信未返回 msg_id：{result}")
            task.status = 1
            task.wx_msg_id = msg_id
            task.actual_time = datetime.now()
            task.fail_reason = ""
            if bundle is not None:
                bundle.status = 2
            elif article is not None:
                article.status = 2
            db.commit()
            result_ok = {"task_id": task.id, "status": 1, "wx_msg_id": msg_id}
            for hook in get_registry().after_hooks:
                try:
                    hook(result_ok)
                except Exception as exc:
                    print(f"[plugin] publish_after 钩子异常: {exc}")
            return result_ok
        except Exception as exc:
            db.rollback()
            task = db.get(PublishTask, task_id)
            if not task:
                return {"task_id": task_id, "status": 2, "fail_reason": wx_error_text(exc)}
            reason = wx_error_text(exc)
            task.retry_count = (task.retry_count or 0) + 1
            if task.retry_count <= MAX_RETRY:
                # 延迟重试，调度任务同样持久化到 SQLite
                run_date = datetime.now() + timedelta(minutes=RETRY_DELAY_MINUTES)
                job_id = f"retry_{task.id}_{task.retry_count}"
                scheduler.add_job(
                    execute_publish,
                    trigger=DateTrigger(run_date=run_date, timezone="Asia/Shanghai"),
                    args=[task.id],
                    id=job_id,
                    replace_existing=True,
                    misfire_grace_time=MISFIRE_GRACE_TIME,
                )
                task.fail_reason = f"第{task.retry_count}次失败: {reason}，{RETRY_DELAY_MINUTES}分钟后重试"
            else:
                task.status = 2
                task.actual_time = datetime.now()
                task.fail_reason = f"最终失败(重试{MAX_RETRY}次): {reason}"
            db.commit()
            return {"task_id": task_id, "status": task.status, "fail_reason": task.fail_reason}


def schedule_task(task: PublishTask) -> None:
    """把待执行任务注册进 APScheduler（已过时间则立即补执行）。"""
    job_id = f"publish_{task.id}"
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)
    run_date = max(task.plan_time, datetime.now() + timedelta(seconds=1))
    scheduler.add_job(
        execute_publish,
        trigger=DateTrigger(run_date=run_date, timezone="Asia/Shanghai"),
        args=[task.id],
        id=job_id,
        replace_existing=True,
        misfire_grace_time=MISFIRE_GRACE_TIME,
    )


def restore_pending_tasks() -> int:
    """服务启动时恢复所有 status=0 的待执行任务；已持久化 jobstore 中的 job 自动续跑。"""
    with SessionLocal() as db:
        pending = db.query(PublishTask).filter(PublishTask.status == 0).order_by(asc(PublishTask.plan_time)).all()
        for task in pending:
            job_id = f"publish_{task.id}"
            if scheduler.get_job(job_id) is None:
                schedule_task(task)
        return len(pending)


# ===================== 页面 =====================
@app.get("/", response_class=HTMLResponse)
async def index():
    path = os.path.join(STATIC_DIR, "index.html")
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


# ===================== 排版主题 / 自定义模板 / Markdown / 一键排版 =====================
def _template_dict(t: Template, include_styles: bool = False) -> dict:
    import json
    data = {
        "key": t.key, "name": t.name, "desc": t.desc,
        "accent": t.accent, "base": t.base or "simple", "builtin": False,
        "create_time": _dt_str(t.create_time), "update_time": _dt_str(t.update_time),
    }
    if include_styles:
        data["styles"] = json.loads(t.styles_json or "{}")
    return data


def _custom_styles(db: Session, key: str) -> dict | None:
    """按模板 key 读取自定义样式；内置/自定义/插件主题均返回样式或 None。"""
    import json
    t = db.query(Template).filter(Template.key == key).first()
    if t:
        return json.loads(t.styles_json or "{}")
    spec = get_registry().custom_themes.get(key)
    if spec:
        return spec.get("styles")
    return None


@app.get("/api/format/themes")
async def get_themes(db: Session = Depends(get_db)):
    """内置主题 + 自定义模板 + 插件主题列表。"""
    custom = [_template_dict(t) for t in db.query(Template).order_by(Template.update_time.desc()).all()]
    plugin = [
        {"key": k, "name": v.get("name", k), "desc": v.get("desc", "插件主题"),
         "accent": v.get("accent", "#333333"), "builtin": False, "from_plugin": True}
        for k, v in get_registry().custom_themes.items()
    ]
    return theme_list() + custom + plugin


@app.get("/api/format/themes/{key}")
async def get_theme_detail(key: str, db: Session = Depends(get_db)):
    """获取模板完整配置（内置/自定义/插件），用于模板编辑与配置指南。"""
    if key in THEMES:
        return {"key": key, "name": THEMES[key]["name"], "desc": THEMES[key]["desc"],
                "accent": THEMES[key]["accent"], "builtin": True,
                "styles": {k: THEMES[key][k] for k in STYLE_KEYS if k in THEMES[key]}}
    spec = get_registry().custom_themes.get(key)
    if spec:
        return {"key": key, "name": spec.get("name", key), "desc": spec.get("desc", ""),
                "accent": spec.get("accent", "#333333"), "builtin": False, "from_plugin": True,
                "styles": spec.get("styles", {})}
    t = db.query(Template).filter(Template.key == key).first()
    if not t:
        raise HTTPException(status_code=404, detail="模板不存在")
    return _template_dict(t, include_styles=True)


@app.post("/api/format/templates")
async def create_template(payload: TemplateIn, db: Session = Depends(get_db)):
    """新建自定义排版模板；styles 中未填写的项自动继承 base 内置主题。"""
    import json
    if payload.key in THEMES:
        raise HTTPException(status_code=400, detail="内置主题 key 不可覆盖，请换一个 key")
    if db.query(Template).filter(Template.key == payload.key).first():
        raise HTTPException(status_code=400, detail="模板 key 已存在")
    base = THEMES.get(payload.base, THEMES["simple"])
    styles = {k: base[k] for k in STYLE_KEYS if k in base}
    for k, v in payload.styles.items():
        if k not in STYLE_KEYS:
            raise HTTPException(status_code=400, detail=f"不支持的样式项：{k}（可用：{', '.join(STYLE_KEYS)}）")
        if v.strip():
            styles[k] = v.strip()
    t = Template(
        key=payload.key, name=payload.name.strip(), desc=payload.desc.strip(),
        accent=payload.accent.strip() or styles.get("accent", "#333333"),
        base=payload.base if payload.base in THEMES else "simple",
        styles_json=json.dumps(styles, ensure_ascii=False),
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return {"msg": "模板已创建", **_template_dict(t, include_styles=True)}


@app.put("/api/format/templates/{key}")
async def update_template(key: str, payload: TemplateIn, db: Session = Depends(get_db)):
    """按 key 更新自定义模板。"""
    import json
    if key in THEMES:
        raise HTTPException(status_code=400, detail="内置主题不可修改，可基于它新建自定义模板")
    t = db.query(Template).filter(Template.key == key).first()
    if not t:
        raise HTTPException(status_code=404, detail="模板不存在")
    base = THEMES.get(payload.base, THEMES["simple"])
    styles = {k: base[k] for k in STYLE_KEYS if k in base}
    for k, v in payload.styles.items():
        if k not in STYLE_KEYS:
            raise HTTPException(status_code=400, detail=f"不支持的样式项：{k}")
        if v.strip():
            styles[k] = v.strip()
    t.name = payload.name.strip()
    t.desc = payload.desc.strip()
    t.accent = payload.accent.strip() or styles.get("accent", "#333333")
    t.base = payload.base if payload.base in THEMES else "simple"
    t.styles_json = json.dumps(styles, ensure_ascii=False)
    db.commit()
    db.refresh(t)
    return {"msg": "模板已更新", **_template_dict(t, include_styles=True)}


@app.delete("/api/format/templates/{key}")
async def delete_template(key: str, db: Session = Depends(get_db)):
    if key in THEMES:
        raise HTTPException(status_code=400, detail="内置主题不可删除")
    t = db.query(Template).filter(Template.key == key).first()
    if not t:
        raise HTTPException(status_code=404, detail="模板不存在")
    db.delete(t)
    db.commit()
    return {"msg": "模板已删除"}


@app.get("/api/format/schema")
async def get_template_schema():
    """返回供 AI 生成模板使用的 JSON Schema 规范与示例。"""
    import json
    path = os.path.join(BASE_DIR, "docs", "模板配置规范.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@app.post("/api/format/templates/import")
async def import_templates(payload: dict | list = Body(...), db: Session = Depends(get_db), replace: bool = Query(default=True)):
    """批量导入 AI 生成的模板 JSON（单对象或数组）；replace=true 时同 key 覆盖更新。"""
    import json
    items = payload if isinstance(payload, list) else [payload]
    if not items or len(items) > 20:
        raise HTTPException(status_code=400, detail="一次可导入 1~20 个模板")
    created, updated = [], []
    for raw in items:
        if not isinstance(raw, dict):
            raise HTTPException(status_code=400, detail="每项必须是 JSON 对象")
        try:
            data = TemplateIn(**raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"模板 {raw.get('key', '?')} 字段不合法：{exc}")
        if data.key in THEMES:
            raise HTTPException(status_code=400, detail=f"内置主题 key 不可覆盖：{data.key}")
        base = THEMES.get(data.base, THEMES["simple"])
        styles = {k: base[k] for k in STYLE_KEYS if k in base}
        for k, v in data.styles.items():
            if k not in STYLE_KEYS:
                raise HTTPException(status_code=400, detail=f"不支持的样式项：{k}（可用：{', '.join(STYLE_KEYS)}）")
            if v.strip():
                styles[k] = v.strip()
        t = db.query(Template).filter(Template.key == data.key).first()
        if t and not replace:
            continue
        if t is None:
            t = Template(key=data.key)
            db.add(t)
            created.append(data.key)
        else:
            updated.append(data.key)
        t.name = data.name.strip()
        t.desc = data.desc.strip()
        t.accent = data.accent.strip() or styles.get("accent", "#333333")
        t.base = data.base if data.base in THEMES else "simple"
        t.styles_json = json.dumps(styles, ensure_ascii=False)
    db.commit()
    return {"created": created, "updated": updated, "msg": f"导入完成：新建 {len(created)} 个，更新 {len(updated)} 个"}


@app.post("/api/format/markdown")
async def format_markdown(payload: FormatIn, db: Session = Depends(get_db)):
    """Markdown → 公众号规范的内联样式 HTML。"""
    return {"html": markdown_to_wechat_html(payload.content, payload.theme, custom=_custom_styles(db, payload.theme))}


@app.post("/api/format/optimize")
async def format_optimize(payload: FormatIn, db: Session = Depends(get_db)):
    """一键排版优化：清除冗余格式、统一段落间距/图片居中/两端对齐并套用主题。"""
    return {"html": optimize_html(payload.content, payload.theme, custom=_custom_styles(db, payload.theme))}


# ===================== 配置 =====================
@app.get("/api/config")
async def get_config_api(db: Session = Depends(get_db)):
    return config_status(db)


@app.post("/api/config")
async def post_config(payload: ConfigIn, db: Session = Depends(get_db)):
    save_config(db, payload.app_id, payload.app_secret)
    return config_status(db)


@app.post("/api/config/refresh_token")
async def post_refresh_token():
    try:
        return refresh_token()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=wx_error_text(exc))


# ===================== 文章草稿 CRUD =====================
@app.get("/api/article/list")
async def get_article_list(db: Session = Depends(get_db)):
    articles = db.query(Article).order_by(Article.update_time.desc()).all()
    return [_article_dict(a) for a in articles]


@app.get("/api/article/{article_id}")
async def get_article(article_id: int, db: Session = Depends(get_db)):
    article = db.get(Article, article_id)
    if not article:
        raise HTTPException(status_code=404, detail="图文不存在")
    return _article_dict(article, include_content=True)


@app.post("/api/article/save")
async def save_article(payload: ArticleIn, db: Session = Depends(get_db)):
    digest = payload.digest.strip() or _auto_digest(payload.content)
    article = Article(
        title=payload.title.strip(),
        author=payload.author.strip(),
        digest=digest,
        content=payload.content,
        cover_media_id=payload.cover_media_id.strip(),
        cover_url=payload.cover_url.strip(),
        status=0,
    )
    db.add(article)
    db.flush()
    _snapshot_version(db, article)
    db.commit()
    db.refresh(article)
    return {"id": article.id, "msg": "保存成功"}


@app.put("/api/article/{article_id}")
async def update_article(article_id: int, payload: ArticleIn, db: Session = Depends(get_db)):
    article = db.get(Article, article_id)
    if not article:
        raise HTTPException(status_code=404, detail="图文不存在")
    changed = any([
        article.title != payload.title.strip(),
        article.author != payload.author.strip(),
        article.digest != (payload.digest.strip() or _auto_digest(payload.content)),
        article.content != payload.content,
        article.cover_media_id != payload.cover_media_id.strip(),
        article.cover_url != payload.cover_url.strip(),
    ])
    article.title = payload.title.strip()
    article.author = payload.author.strip()
    article.digest = payload.digest.strip() or _auto_digest(payload.content)
    article.content = payload.content
    article.cover_media_id = payload.cover_media_id.strip()
    article.cover_url = payload.cover_url.strip()
    # 修改内容后需重新同步微信素材
    article.wx_media_id = ""
    if article.status != 2:
        article.status = 0
    if changed:
        _snapshot_version(db, article)
    db.commit()
    return {"id": article.id, "msg": "更新成功"}


@app.delete("/api/article/{article_id}")
async def delete_article(article_id: int, db: Session = Depends(get_db)):
    article = db.get(Article, article_id)
    if not article:
        raise HTTPException(status_code=404, detail="图文不存在")
    db.query(PublishTask).filter(PublishTask.article_id == article_id).delete(synchronize_session=False)
    db.query(ArticleVersion).filter(ArticleVersion.article_id == article_id).delete(synchronize_session=False)
    db.delete(article)
    db.commit()
    return {"msg": "删除成功"}


# ===================== 草稿版本历史 =====================
@app.get("/api/article/{article_id}/versions")
async def get_versions(article_id: int, db: Session = Depends(get_db)):
    """列出文章最近 10 个草稿版本（不含正文以减小体积，详情通过 /versions/{version_id} 获取）。"""
    rows = (db.query(ArticleVersion)
            .filter(ArticleVersion.article_id == article_id)
            .order_by(ArticleVersion.version_no.desc()).all())
    return [{k: v for k, v in _version_dict(r).items() if k != "content"} for r in rows]


@app.get("/api/article/versions/{version_id}")
async def get_version_detail(version_id: int, compare_to: int | None = Query(default=None), db: Session = Depends(get_db)):
    """获取指定版本详情；compare_to 可为另一版本 ID 或 0（表示与当前草稿对比）。"""
    v = db.get(ArticleVersion, version_id)
    if not v:
        raise HTTPException(status_code=404, detail="版本不存在")
    data = _version_dict(v)
    if compare_to is not None:
        if compare_to == 0:
            cur = db.get(Article, v.article_id)
            old_content, new_content = (v.content, cur.content) if cur else (v.content, "")
            data["diff"] = diff_paragraphs(old_content, new_content)
        else:
            other = db.get(ArticleVersion, compare_to)
            if other:
                data["diff"] = diff_paragraphs(other.content, v.content)
    return data


@app.post("/api/article/versions/{version_id}/restore")
async def restore_version(version_id: int, db: Session = Depends(get_db)):
    """一键回退到指定历史版本（回退本身也会生成一个新版本，避免丢失当前内容）。"""
    v = db.get(ArticleVersion, version_id)
    if not v:
        raise HTTPException(status_code=404, detail="版本不存在")
    article = db.get(Article, v.article_id)
    if not article:
        raise HTTPException(status_code=404, detail="图文不存在")
    _snapshot_version(db, article)
    article.title = v.title
    article.author = v.author
    article.digest = v.digest
    article.content = v.content
    article.cover_media_id = v.cover_media_id
    article.cover_url = v.cover_url
    article.wx_media_id = ""
    if article.status != 2:
        article.status = 0
    db.commit()
    return {"id": article.id, "msg": f"已回退到版本 v{v.version_no}", **_article_dict(article, include_content=True)}


# ===================== 图片 / 素材上传 =====================
@app.post("/api/material/upload_image")
async def upload_image(
    file: UploadFile = File(...),
    article_id: int | None = Query(default=None, description="传入时自动替换该文章正文中的图片 URL"),
    old_url: str | None = Query(default=None, description="需要替换的正文图片 URL"),
    db: Session = Depends(get_db),
):
    """上传图片到微信永久素材；若提供文章信息则同时替换正文图片 URL。"""
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传文件为空")
    try:
        client = get_wx_client(db)
        result = client.material.add("image", io.BytesIO(data))
        media_id = result["media_id"]
        url = result.get("url", "")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"上传失败：{_clean_error(wx_error_text(exc))}")

    # 本地记录素材
    mat = db.query(Material).filter(Material.media_id == media_id).first()
    if mat is None:
        mat = Material(media_id=media_id, url=url, name=file.filename or "")
        db.add(mat)
    else:
        mat.url = url
        mat.name = file.filename or mat.name

    replaced = False
    if article_id is not None:
        article = db.get(Article, article_id)
        if article:
            target = old_url or ""
            if target:
                article.content = _replace_content_images(article.content, {html.unescape(target): url})
                replaced = True
            else:
                # 未指定 old_url 时，替换正文中首个未在微信素材库中的图片地址
                candidates = _html_attr_values(article.content, "src") + _html_attr_values(article.content, "data-src")
                known = {m.url for m in db.query(Material).all() if m.url}
                for candidate in candidates:
                    if candidate and candidate not in known and not candidate.startswith("data:"):
                        article.content = _replace_content_images(article.content, {candidate: url})
                        replaced = True
                        break
    db.commit()
    return {"media_id": media_id, "url": url, "replaced": replaced}


@app.post("/api/material/cover")
async def upload_cover(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """封面图上传微信永久素材（image 类型即可作为 thumb_media_id）。"""
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传文件为空")
    try:
        client = get_wx_client(db)
        result = client.material.add("image", io.BytesIO(data))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"封面上传失败：{_clean_error(wx_error_text(exc))}")
    media_id, url = result["media_id"], result.get("url", "")
    mat = db.query(Material).filter(Material.media_id == media_id).first()
    if mat is None:
        db.add(Material(media_id=media_id, url=url, name=file.filename or "封面"))
    db.commit()
    return {"media_id": media_id, "url": url}


@app.post("/api/material/sync")
async def sync_materials(
    media_type: str = Query(default="image", pattern="^(image|news|voice|video)$"),
    offset: int = Query(default=0, ge=0),
    count: int = Query(default=20, ge=1, le=20),
    db: Session = Depends(get_db),
):
    """从微信拉取永久素材列表并缓存到本地 material 表。"""
    try:
        client = get_wx_client(db)
        result = client.material.batchget(media_type, offset=offset, count=count)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=wx_error_text(exc))
    items = result.get("item", []) or []
    saved = 0
    for item in items:
        media_id = item.get("media_id")
        if not media_id:
            continue
        mat = db.query(Material).filter(Material.media_id == media_id).first()
        if mat is None:
            mat = Material(media_id=media_id)
            db.add(mat)
        mat.url = item.get("url", "") or item.get("content", {}).get("news_item", [{}])[0].get("url", "")
        mat.name = item.get("name", "")
    db.commit()
    return {"total_count": result.get("total_count", 0), "item_count": result.get("item_count", len(items)), "synced": len(items)}


@app.get("/api/material/list")
async def get_material_list(db: Session = Depends(get_db)):
    items = db.query(Material).order_by(Material.id.desc()).all()
    return [{"id": m.id, "media_id": m.media_id, "url": m.url, "name": m.name,
             "update_time": _dt_str(m.update_time)} for m in items]


# ===================== 同步图文到微信 =====================
@app.post("/api/article/sync/{article_id}")
async def sync_article(article_id: int, db: Session = Depends(get_db)):
    article = db.get(Article, article_id)
    if not article:
        raise HTTPException(status_code=404, detail="图文不存在")
    if not article.title.strip():
        raise HTTPException(status_code=400, detail="标题不能为空")
    if not article.cover_media_id:
        raise HTTPException(status_code=400, detail="请先上传封面图获取 thumb_media_id")
    if not article.content.strip():
        raise HTTPException(status_code=400, detail="正文不能为空")

    try:
        client = get_wx_client(db)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=wx_error_text(exc))

    # 同步前把正文中的本地图片 URL 批量替换为微信永久素材 URL
    src_urls = _html_attr_values(article.content, "src") + _html_attr_values(article.content, "data-src")
    url_map = {u: m.url for u in src_urls for m in [db.query(Material).filter(Material.url == u).first()] if m and m.url}
    content = _replace_content_images(article.content, url_map)
    article.content = content

    articles = [{
        "title": article.title,
        "author": article.author,
        "digest": article.digest or _auto_digest(content),
        "content": content,
        "thumb_media_id": article.cover_media_id,
        "show_cover_pic": 1,
        "content_source_url": "",
    }]
    try:
        result = client.material.add_articles(articles)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=wx_error_text(exc))
    article.wx_media_id = result["media_id"]
    article.status = 1
    db.commit()
    return {"media_id": article.wx_media_id, "msg": "同步成功"}


# ===================== 多图文可视化编排（最多 8 条） =====================
def _bundle_dict(b: NewsBundle, include_items: bool = False) -> dict:
    import json
    data = {
        "id": b.id, "title": b.title, "wx_media_id": b.wx_media_id, "status": b.status,
        "count": len(json.loads(b.items_json or "[]")),
        "create_time": _dt_str(b.create_time), "update_time": _dt_str(b.update_time),
    }
    if include_items:
        data["items"] = json.loads(b.items_json or "[]")
    return data


@app.get("/api/bundle/list")
async def get_bundle_list(db: Session = Depends(get_db)):
    rows = db.query(NewsBundle).order_by(NewsBundle.update_time.desc()).all()
    return [_bundle_dict(b) for b in rows]


@app.get("/api/bundle/{bundle_id}")
async def get_bundle(bundle_id: int, db: Session = Depends(get_db)):
    b = db.get(NewsBundle, bundle_id)
    if not b:
        raise HTTPException(status_code=404, detail="多图文不存在")
    return _bundle_dict(b, include_items=True)


@app.post("/api/bundle/save")
async def save_bundle(payload: BundleIn, db: Session = Depends(get_db)):
    import json
    if not payload.items:
        raise HTTPException(status_code=400, detail="多图文至少需要 1 条内容")
    items = [i.model_dump() for i in payload.items]
    b = NewsBundle(
        title=payload.title.strip() or (items[0]["title"] or "未命名多图文"),
        items_json=json.dumps(items, ensure_ascii=False),
        status=0, wx_media_id="",
    )
    db.add(b)
    db.commit()
    db.refresh(b)
    return {"id": b.id, "msg": "多图文保存成功", **_bundle_dict(b, include_items=True)}


@app.put("/api/bundle/{bundle_id}")
async def update_bundle(bundle_id: int, payload: BundleIn, db: Session = Depends(get_db)):
    import json
    b = db.get(NewsBundle, bundle_id)
    if not b:
        raise HTTPException(status_code=404, detail="多图文不存在")
    if not payload.items:
        raise HTTPException(status_code=400, detail="多图文至少需要 1 条内容")
    items = [i.model_dump() for i in payload.items]
    b.title = payload.title.strip() or (items[0]["title"] or "未命名多图文")
    b.items_json = json.dumps(items, ensure_ascii=False)
    b.wx_media_id = ""
    b.status = 0
    db.commit()
    return {"id": b.id, "msg": "多图文更新成功", **_bundle_dict(b, include_items=True)}


@app.delete("/api/bundle/{bundle_id}")
async def delete_bundle(bundle_id: int, db: Session = Depends(get_db)):
    b = db.get(NewsBundle, bundle_id)
    if not b:
        raise HTTPException(status_code=404, detail="多图文不存在")
    db.query(PublishTask).filter(PublishTask.bundle_id == bundle_id).delete(synchronize_session=False)
    db.delete(b)
    db.commit()
    return {"msg": "删除成功"}


@app.post("/api/bundle/sync/{bundle_id}")
async def sync_bundle(bundle_id: int, db: Session = Depends(get_db)):
    """把最多 8 条图文一次性同步为单条微信永久图文素材。"""
    import json
    b = db.get(NewsBundle, bundle_id)
    if not b:
        raise HTTPException(status_code=404, detail="多图文不存在")
    items = json.loads(b.items_json or "[]")
    if not items or len(items) > 8:
        raise HTTPException(status_code=400, detail="多图文条数须为 1~8 条")
    articles = []
    for i, item in enumerate(items):
        if not (item.get("title") or "").strip():
            raise HTTPException(status_code=400, detail=f"第 {i + 1} 条缺少标题")
        if not item.get("cover_media_id"):
            raise HTTPException(status_code=400, detail=f"第 {i + 1} 条缺少封面图")
        content = item.get("content") or ""
        if not content.strip():
            raise HTTPException(status_code=400, detail=f"第 {i + 1} 条正文为空")
        articles.append({
            "title": item["title"],
            "author": item.get("author", ""),
            "digest": item.get("digest") or _auto_digest(content),
            "content": content,
            "thumb_media_id": item["cover_media_id"],
            "show_cover_pic": 1,
            "content_source_url": "",
        })
    try:
        client = get_wx_client(db)
        result = client.material.add_articles(articles)
        b.wx_media_id = result["media_id"]
        b.status = 1
        db.commit()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=wx_error_text(exc))
    return {"media_id": b.wx_media_id, "msg": f"已同步 {len(articles)} 条图文"}


# ===================== 发布 =====================
@app.post("/api/publish/create")
async def create_publish_task(payload: PublishIn, db: Session = Depends(get_db)):
    bundle = None
    article = None
    if payload.bundle_id:
        bundle = db.get(NewsBundle, payload.bundle_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="多图文不存在")
    else:
        article = db.get(Article, payload.article_id) if payload.article_id else None
        if not article:
            raise HTTPException(status_code=404, detail="图文不存在")

    if not payload.plan_time:
        # 立即发布同样走 publish_task 记录与统一发布流程
        task = PublishTask(article_id=article.id if article else None,
                           bundle_id=bundle.id if bundle else None,
                           plan_time=datetime.now(), status=0)
        db.add(task)
        db.commit()
        db.refresh(task)
        result = execute_publish(task.id)
        if result["status"] != 1:
            raise HTTPException(status_code=500, detail=result.get("fail_reason", "发布失败"))
        return {"task_id": task.id, "wx_msg_id": result.get("wx_msg_id", ""), "msg": "发布成功"}

    plan_time = _parse_plan_time(payload.plan_time)
    if plan_time <= datetime.now():
        raise HTTPException(status_code=400, detail="定时发布时间必须晚于当前时间")
    task = PublishTask(article_id=article.id if article else None,
                       bundle_id=bundle.id if bundle else None,
                       plan_time=plan_time, status=0)
    db.add(task)
    db.commit()
    db.refresh(task)
    schedule_task(task)
    return {"task_id": task.id, "msg": "定时任务创建成功"}


@app.post("/api/publish/schedule")
async def create_schedule_task(
    article_id: int = Form(...),
    plan_time: str = Form(...),
    db: Session = Depends(get_db),
):
    """v2 兼容接口：表单方式创建持久化定时任务。"""
    return await create_publish_task(PublishIn(article_id=article_id, plan_time=plan_time), db)


@app.post("/api/publish/now/{article_id}")
async def publish_now(article_id: int, db: Session = Depends(get_db)):
    """复用统一发布流程。"""
    return await create_publish_task(PublishIn(article_id=article_id, plan_time=None), db)


@app.get("/api/publish/list")
async def get_publish_list(
    status: int | None = Query(default=None),
    article_id: int | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    query = db.query(PublishTask)
    if status is not None:
        query = query.filter(PublishTask.status == status)
    if article_id is not None:
        query = query.filter(PublishTask.article_id == article_id)
    tasks = query.order_by(PublishTask.create_time.desc()).limit(limit).all()
    return [_task_dict(t, db) for t in tasks]


# ===================== 基础数据 =====================
@app.get("/api/stats/summary")
async def get_stats_summary(
    begin_date: str = Query(default=None, description="YYYY-MM-DD，默认近 7 天"),
    end_date: str = Query(default=None, description="YYYY-MM-DD，默认昨天"),
    db: Session = Depends(get_db),
):
    """拉取微信基础数据：用户增减、图文阅读、图文分享与点赞。"""
    end = datetime.strptime(end_date, "%Y-%m-%d").date() if end_date else date.today() - timedelta(days=1)
    begin = datetime.strptime(begin_date, "%Y-%m-%d").date() if begin_date else end - timedelta(days=6)
    if begin > end:
        raise HTTPException(status_code=400, detail="begin_date 不能晚于 end_date")
    try:
        client = get_wx_client(db)
        user_summary = client.datacube.get_user_summary(begin, end)
        article_read = client.datacube.get_user_read(begin, end)
        article_share = client.datacube.get_user_share(begin, end)
        article_total = client.datacube.get_article_total(begin, end)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=wx_error_text(exc))
    return {
        "begin_date": begin.isoformat(),
        "end_date": end.isoformat(),
        "user_summary": user_summary,
        "article_read": article_read,
        "article_share": article_share,
        "article_total": article_total,
    }


@app.post("/api/stats/sync_articles")
async def sync_article_stats(
    begin_date: str = Query(default=None),
    end_date: str = Query(default=None),
    db: Session = Depends(get_db),
):
    """拉取单篇群发图文的阅读/在看/分享/收藏数据，自动更新到对应发布记录。"""
    end = datetime.strptime(end_date, "%Y-%m-%d").date() if end_date else date.today() - timedelta(days=1)
    begin = datetime.strptime(begin_date, "%Y-%m-%d").date() if begin_date else end - timedelta(days=29)
    if begin > end:
        raise HTTPException(status_code=400, detail="begin_date 不能晚于 end_date")
    try:
        client = get_wx_client(db)
        rows = client.datacube.get_article_total(begin, end) or []
    except Exception as exc:
        raise HTTPException(status_code=500, detail=wx_error_text(exc))

    # 按 msgid 汇总各日明细
    by_msgid: dict[str, dict] = {}
    for row in rows:
        msgid = str(row.get("msgid", ""))
        if not msgid:
            continue
        agg = by_msgid.setdefault(msgid, {"title": row.get("title", ""),
                                          "read_count": 0, "like_count": 0,
                                          "share_count": 0, "fav_count": 0})
        for d in row.get("details", []) or []:
            agg["read_count"] += int(d.get("int_page_read_count") or 0)
            agg["like_count"] += int(d.get("like_count") or 0)
            agg["share_count"] += int(d.get("share_count") or 0)
            agg["fav_count"] += int(d.get("add_to_fav_count") or 0)

    tasks = db.query(PublishTask).filter(PublishTask.wx_msg_id != "", PublishTask.wx_msg_id.isnot(None)).all()
    updated = 0
    for t in tasks:
        metrics = by_msgid.get(str(t.wx_msg_id))
        if metrics:
            t.read_count = metrics["read_count"]
            t.like_count = metrics["like_count"]
            t.share_count = metrics["share_count"]
            t.fav_count = metrics["fav_count"]
            updated += 1
    db.commit()
    return {"begin_date": begin.isoformat(), "end_date": end.isoformat(),
            "fetched": len(by_msgid), "updated": updated}


@app.get("/api/stats/ranking")
async def get_content_ranking(
    sort_by: str = Query(default="read_count", pattern="^(read_count|like_count|share_count|share_rate)$"),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """内容效果榜单：按阅读量、点赞、分享或分享率排序。"""
    tasks = (db.query(PublishTask)
             .filter(PublishTask.status == 1)
             .order_by(PublishTask.actual_time.desc()).all())
    rows = [_task_dict(t, db) for t in tasks]
    rows.sort(key=lambda r: r.get(sort_by) or 0, reverse=True)
    return rows[:limit]


@app.get("/api/stats/best_time")
async def get_best_publish_time(db: Session = Depends(get_db)):
    """基于历史发文数据与阅读表现，统计各时段/星期表现并推荐最优发布时段。"""
    tasks = (db.query(PublishTask)
             .filter(PublishTask.status == 1, PublishTask.actual_time.isnot(None))
             .all())
    hours: dict[int, dict] = {}
    weekdays: dict[int, dict] = {}
    for t in tasks:
        dt = t.actual_time
        reads = t.read_count or 0
        for bucket, key in ((hours, dt.hour), (weekdays, dt.weekday())):
            item = bucket.setdefault(key, {"count": 0, "total_reads": 0, "avg_reads": 0})
            item["count"] += 1
            item["total_reads"] += reads
    for bucket in (hours, weekdays):
        for item in bucket.values():
            item["avg_reads"] = round(item["total_reads"] / item["count"], 1)
    best_hour = max(hours, key=lambda h: (hours[h]["avg_reads"], hours[h]["count"])) if hours else None
    best_day = max(weekdays, key=lambda d: (weekdays[d]["avg_reads"], weekdays[d]["count"])) if weekdays else None
    day_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    return {
        "sample_count": len(tasks),
        "hours": [{"hour": h, **hours[h]} for h in sorted(hours)],
        "weekdays": [{"weekday": d, "name": day_names[d], **weekdays[d]} for d in sorted(weekdays)],
        "recommendation": (f"{day_names[best_day]} {best_hour:02d}:00" if best_day is not None and best_hour is not None else "暂无足够历史数据"),
    }

# ===================== 跨平台同步 =====================
@app.get("/api/platform/list")
async def get_platforms():
    """支持的平台与格式列表。"""
    return list_platforms()


@app.post("/api/platform/adapt")
async def adapt_platform(payload: PlatformSyncIn):
    """把文章正文适配为指定平台格式（不落库，仅预览/复制用）。"""
    with SessionLocal() as db:
        article = db.get(Article, payload.article_id)
        if not article:
            raise HTTPException(status_code=404, detail="图文不存在")
        article_content = article.content
        article_title = article.title
    try:
        content = adapt(payload.platform, article_content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"platform": payload.platform, "title": article_title, "content": content}


@app.post("/api/platform/sync")
async def sync_platform(payload: PlatformSyncIn, db: Session = Depends(get_db)):
    """把文章适配并记录跨平台发布状态；提供 webhook_url 时同步推送。"""
    article = db.get(Article, payload.article_id)
    if not article:
        raise HTTPException(status_code=404, detail="图文不存在")
    if payload.platform not in ADAPTERS:
        raise HTTPException(status_code=400, detail=f"不支持的平台：{payload.platform}")
    try:
        content = adapt(payload.platform, article.content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    record = db.query(PlatformSync).filter(
        PlatformSync.article_id == payload.article_id,
        PlatformSync.platform == payload.platform).first()
    if record is None:
        record = PlatformSync(article_id=payload.article_id, platform=payload.platform)
        db.add(record)
    record.title = article.title
    record.content = content
    record.message = ""

    webhook_result = None
    if payload.webhook_url.strip():
        try:
            webhook_result = push_webhook(payload.webhook_url.strip(), {
                "platform": payload.platform,
                "title": article.title,
                "content": content,
                "digest": article.digest,
                "source": "wxpublish",
            })
            record.status = "success"
            record.message = f"Webhook 推送成功（HTTP {webhook_result.get('status')}）"
        except Exception as exc:
            record.status = "failed"
            record.message = f"Webhook 推送失败：{exc}"
    else:
        # 无 webhook 时标记为「已适配待发布」，供后续开放接口对接
        record.status = "success"
        record.message = "已生成适配内容（未配置 Webhook，可复制到对应平台后台发布）"
    db.commit()
    db.refresh(record)
    return {"id": record.id, "platform": record.platform, "status": record.status,
            "message": record.message, "content": record.content, "webhook": webhook_result}


@app.get("/api/platform/records")
async def get_platform_records(article_id: int | None = Query(default=None), db: Session = Depends(get_db)):
    """查询跨平台发布状态记录。"""
    q = db.query(PlatformSync)
    if article_id is not None:
        q = q.filter(PlatformSync.article_id == article_id)
    rows = q.order_by(PlatformSync.update_time.desc()).all()
    return [{
        "id": r.id, "article_id": r.article_id, "platform": r.platform, "title": r.title,
        "status": r.status, "external_url": r.external_url, "message": r.message,
        "update_time": _dt_str(r.update_time),
    } for r in rows]


# ===================== AI 助手 =====================
@app.post("/api/ai/titles")
async def ai_titles(payload: AIIn):
    if not payload.topic.strip():
        raise HTTPException(status_code=400, detail="请输入主题")
    try:
        return {"titles": generate_titles(payload.topic.strip(), max(1, min(payload.n, 10)))}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"标题生成失败：{exc}")


@app.post("/api/ai/polish")
async def ai_polish(payload: AIIn):
    if not payload.content.strip():
        raise HTTPException(status_code=400, detail="请输入正文")
    try:
        return {"content": polish_content(payload.content)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"润色失败：{exc}")


@app.post("/api/ai/summarize")
async def ai_summarize(payload: AIIn):
    if not payload.content.strip():
        raise HTTPException(status_code=400, detail="请输入正文")
    return {"summary": summarize(payload.content, max(20, min(payload.limit, 500)))}


@app.post("/api/ai/proofread")
async def ai_proofread(payload: AIIn):
    if not payload.content.strip():
        raise HTTPException(status_code=400, detail="请输入正文")
    return proofread(payload.content)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
