"""个人公众号发布工具 - FastAPI 后端入口。"""
from __future__ import annotations

import html
import io
import os
import re
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta

from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.date import DateTrigger
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import asc
from sqlalchemy.orm import Session
from wechatpy.exceptions import WeChatException

from db import Article, Material, PublishTask, SessionLocal, engine, get_db
from wx_client import config_status, get_wx_client, refresh_token, save_config, wx_error_text

BASE_DIR = os.path.dirname(__file__)
STATIC_DIR = os.path.join(BASE_DIR, "static")
os.makedirs(STATIC_DIR, exist_ok=True)

MAX_RETRY = 2  # 发布失败后自动重试 2 次
RETRY_DELAY_MINUTES = 2
MISFIRE_GRACE_TIME = 3600  # 错过 1 小时内自动补执行

# 任务持久化到 SQLite，重启/宕机恢复后定时任务不丢失
scheduler = BackgroundScheduler(
    jobstores={"default": SQLAlchemyJobStore(engine=engine)},
    timezone="Asia/Shanghai",
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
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
    article_id: int
    plan_time: str | None = None  # YYYY-MM-DD HH:MM:SS，为空表示立即发布


class MaterialIn(BaseModel):
    media_id: str
    url: str = ""
    name: str = ""


# ===================== 工具函数 =====================
def _dt_str(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ""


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
    article = db.get(Article, t.article_id)
    return {
        "id": t.id,
        "article_id": t.article_id,
        "article_title": article.title if article else "",
        "plan_time": _dt_str(t.plan_time),
        "actual_time": _dt_str(t.actual_time),
        "status": t.status,
        "wx_msg_id": t.wx_msg_id,
        "fail_reason": t.fail_reason,
        "retry_count": t.retry_count or 0,
        "create_time": _dt_str(t.create_time),
    }


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "").strip()


def _auto_digest(content: str, limit: int = 120) -> str:
    return _strip_tags(content)[:limit]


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

        article = db.get(Article, task.article_id)
        try:
            if not article:
                raise RuntimeError("图文不存在")
            if not article.wx_media_id:
                raise RuntimeError("图文素材未同步到微信")
            client = get_wx_client(db)
            result = client.message.send_mass_article(None, article.wx_media_id, is_to_all=True)
            msg_id = str(result.get("msg_id") or "")
            if not msg_id:
                raise RuntimeError(f"微信未返回 msg_id：{result}")
            task.status = 1
            task.wx_msg_id = msg_id
            task.actual_time = datetime.now()
            task.fail_reason = ""
            article.status = 2
            db.commit()
            return {"task_id": task.id, "status": 1, "wx_msg_id": msg_id}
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
    db.commit()
    db.refresh(article)
    return {"id": article.id, "msg": "保存成功"}


@app.put("/api/article/{article_id}")
async def update_article(article_id: int, payload: ArticleIn, db: Session = Depends(get_db)):
    article = db.get(Article, article_id)
    if not article:
        raise HTTPException(status_code=404, detail="图文不存在")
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
    db.commit()
    return {"id": article.id, "msg": "更新成功"}


@app.delete("/api/article/{article_id}")
async def delete_article(article_id: int, db: Session = Depends(get_db)):
    article = db.get(Article, article_id)
    if not article:
        raise HTTPException(status_code=404, detail="图文不存在")
    db.query(PublishTask).filter(PublishTask.article_id == article_id).delete(synchronize_session=False)
    db.delete(article)
    db.commit()
    return {"msg": "删除成功"}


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
        raise HTTPException(status_code=500, detail=f"上传失败：{wx_error_text(exc)}")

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
        raise HTTPException(status_code=500, detail=f"封面上传失败：{wx_error_text(exc)}")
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


# ===================== 发布 =====================
@app.post("/api/publish/create")
async def create_publish_task(payload: PublishIn, db: Session = Depends(get_db)):
    article = db.get(Article, payload.article_id)
    if not article:
        raise HTTPException(status_code=404, detail="图文不存在")

    if not payload.plan_time:
        # 立即发布同样走 publish_task 记录与统一发布流程
        task = PublishTask(article_id=payload.article_id, plan_time=datetime.now(), status=0)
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
    task = PublishTask(article_id=payload.article_id, plan_time=plan_time, status=0)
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

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
