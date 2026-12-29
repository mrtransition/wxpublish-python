"""使用 mock 微信客户端验证完整发布闭环（不依赖真实公众号凭据）。"""
from __future__ import annotations

import os
import tempfile
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

# 在导入 main 之前指向临时数据库，避免污染工作目录
_TMP_DB = os.path.join(tempfile.mkdtemp(prefix="wx_publish_test_"), "test.db")
os.environ["WX_DB_PATH"] = _TMP_DB
os.environ["WX_SECRET_KEY"] = "test-secret-key"

import db as db_module  # noqa: E402
import main  # noqa: E402
import wx_client as wx_module  # noqa: E402


@pytest.fixture()
def client(monkeypatch):
    fake = MagicMock()
    fake.material.add.side_effect = lambda typ, fp: {"media_id": f"img_{abs(hash(fp.read())) % 100000}", "url": "https://mmbiz.qpic.cn/mock_image"}
    fake.material.add_articles.return_value = {"media_id": "wx_news_001"}
    fake.material.batchget.return_value = {
        "total_count": 1, "item_count": 1,
        "item": [{"media_id": "img_1", "url": "https://mmbiz.qpic.cn/mock_image", "name": "test"}],
    }
    fake.message.send_mass_article.return_value = {"msg_id": 10000001, "msg_type": 1}
    fake.datacube.get_user_summary.return_value = [{"ref_date": "2026-01-01", "new_user": 3}]
    fake.datacube.get_user_read.return_value = [{"ref_date": "2026-01-01", "int_page_read_count": 10}]
    fake.datacube.get_user_share.return_value = [{"ref_date": "2026-01-01", "share_count": 2}]
    fake.datacube.get_article_total.return_value = [{"ref_date": "2026-01-01", "like_count": 4}]
    fake.fetch_access_token.return_value = {"access_token": "TOKEN_X", "expires_in": 7200}

    monkeypatch.setattr(wx_module, "get_wx_client", lambda db=None: fake)
    monkeypatch.setattr(main, "get_wx_client", lambda db=None: fake)
    monkeypatch.setattr(main, "refresh_token", lambda: {"expires_in": 7200})

    # 清理数据库表
    db_module.Base.metadata.drop_all(bind=db_module.engine)
    db_module.Base.metadata.create_all(bind=db_module.engine)
    wx_module.invalidate_client()
    if main.scheduler.running:
        main.scheduler.shutdown(wait=False)
    with TestClient(main.app) as c:
        yield c, fake
    if main.scheduler.running:
        main.scheduler.shutdown(wait=False)


def test_config_secret_encrypted(client):
    c, fake = client
    r = c.post("/api/config", json={"app_id": "wx_test_id", "app_secret": "super_secret_value"})
    assert r.status_code == 200
    assert r.json()["configured"] is True
    with db_module.SessionLocal() as db:
        cfg = db.get(db_module.WxConfig, 1)
        assert cfg.app_id == "wx_test_id"
        assert "super_secret_value" not in cfg.app_secret_enc
        assert wx_module.decrypt_secret(cfg.app_secret_enc) == "super_secret_value"
    assert "super_secret_value" not in c.get("/api/config").text


def test_article_crud_and_full_publish_flow(client):
    c, fake = client
    c.post("/api/config", json={"app_id": "wxid", "app_secret": "secret"})

    # 保存草稿（不传 digest 也应自动摘要）
    r = c.post("/api/article/save", json={"title": "测试图文", "author": "作者", "content": "<p>你好世界</p><img src='/local/1.png'>"})
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    detail = c.get(f"/api/article/{aid}").json()
    assert detail["digest"] == "你好世界"

    # 更新草稿
    r = c.put(f"/api/article/{aid}", json={"title": "测试图文2", "author": "作者", "digest": "自定义摘要", "content": "<p>正文</p>", "cover_media_id": "", "cover_url": ""})
    assert r.status_code == 200
    assert c.get(f"/api/article/{aid}").json()["title"] == "测试图文2"

    # 上传封面
    r = c.post("/api/material/cover", files={"file": ("cover.png", b"PNGDATA", "image/png")})
    assert r.status_code == 200, r.text
    cover_id = r.json()["media_id"]
    assert r.json()["url"]

    # 上传正文图片并替换 URL
    r = c.put(f"/api/article/{aid}", json={"title": "测试图文2", "content": "<p>正文</p><img src='/local/1.png'>", "cover_media_id": cover_id})
    assert r.status_code == 200
    r = c.post("/api/material/upload_image?article_id=" + str(aid) + "&old_url=%2Flocal%2F1.png",
               files={"file": ("a.png", b"IMGDATA", "image/png")})
    assert r.status_code == 200, r.text
    assert r.json()["replaced"] is True
    assert "https://mmbiz.qpic.cn/mock_image" in c.get(f"/api/article/{aid}").json()["content"]

    # 同步微信图文素材
    r = c.post(f"/api/article/sync/{aid}")
    assert r.status_code == 200, r.text
    assert r.json()["media_id"] == "wx_news_001"
    sent = fake.material.add_articles.call_args[0][0][0]
    assert sent["thumb_media_id"] == cover_id
    assert "https://mmbiz.qpic.cn/mock_image" in sent["content"]
    assert c.get(f"/api/article/{aid}").json()["status"] == 1

    # 立即发布（统一流程并记录 publish_task）
    r = c.post(f"/api/publish/now/{aid}")
    assert r.status_code == 200, r.text
    assert r.json()["wx_msg_id"] == "10000001"
    assert c.get(f"/api/article/{aid}").json()["status"] == 2
    records = c.get("/api/publish/list").json()
    assert len(records) == 1 and records[0]["status"] == 1 and records[0]["wx_msg_id"] == "10000001"


def test_scheduled_publish_and_restart_recovery(client):
    c, fake = client
    c.post("/api/config", json={"app_id": "wxid", "app_secret": "secret"})
    r = c.post("/api/article/save", json={"title": "定时文章", "content": "<p>hello</p>", "cover_media_id": "cover_1"})
    aid = r.json()["id"]
    assert c.post(f"/api/article/sync/{aid}").status_code == 200

    plan = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    r = c.post("/api/publish/create", json={"article_id": aid, "plan_time": plan})
    assert r.status_code == 200, r.text
    tid = r.json()["task_id"]
    job_id = f"publish_{tid}"
    assert main.scheduler.get_job(job_id) is not None

    # 模拟重启：清掉调度器中的 job，再调用恢复逻辑
    main.scheduler.remove_job(job_id)
    assert main.scheduler.get_job(job_id) is None
    count = main.restore_pending_tasks()
    assert count >= 1
    assert main.scheduler.get_job(job_id) is not None

    # 强制立刻执行该任务验证发布结果记录
    res = main.execute_publish(tid)
    assert res["status"] == 1
    rec = [x for x in c.get("/api/publish/list").json() if x["id"] == tid][0]
    assert rec["status"] == 1 and rec["actual_time"]


def test_publish_failure_recorded(client):
    c, fake = client
    c.post("/api/config", json={"app_id": "wxid", "app_secret": "secret"})
    aid = c.post("/api/article/save", json={"title": "未同步文章", "content": "<p>x</p>"}).json()["id"]
    r = c.post("/api/publish/now/" + str(aid))
    assert r.status_code == 500
    rec = c.get("/api/publish/list").json()[0]
    assert rec["status"] == 0 and "未同步" in rec["fail_reason"] and rec["retry_count"] == 1
    # 重试 2 次后最终失败
    main.execute_publish(rec["id"])
    main.execute_publish(rec["id"])
    rec = [x for x in c.get("/api/publish/list").json() if x["id"] == rec["id"]][0]
    assert rec["status"] == 2 and rec["retry_count"] == 3 and "最终失败" in rec["fail_reason"]


def test_schedule_form_endpoint_and_jobstore_persistence(client):
    c, fake = client
    c.post("/api/config", json={"app_id": "wxid", "app_secret": "secret"})
    aid = c.post("/api/article/save", json={"title": "表单定时", "content": "<p>hi</p>", "cover_media_id": "cover_1"}).json()["id"]
    assert c.post(f"/api/article/sync/{aid}").status_code == 200
    plan = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
    r = c.post("/api/publish/schedule", data={"article_id": str(aid), "plan_time": plan})
    assert r.status_code == 200, r.text
    tid = r.json()["task_id"]
    assert main.scheduler.get_job(f"publish_{tid}") is not None
    # 校验 APScheduler 任务已持久化在 SQLite 的 apscheduler_jobs 表中
    with db_module.engine.connect() as conn:
        from sqlalchemy import text
        cnt = conn.execute(text("SELECT count(*) FROM apscheduler_jobs")).scalar()
    assert cnt >= 1
    # 模拟重启：仅清空内存调度器后恢复
    main.scheduler.remove_all_jobs()
    assert main.restore_pending_tasks() >= 1
    assert main.scheduler.get_job(f"publish_{tid}") is not None


def test_materials_and_stats(client):
    c, fake = client
    c.post("/api/config", json={"app_id": "wxid", "app_secret": "secret"})
    r = c.post("/api/material/sync?media_type=image")
    assert r.status_code == 200 and r.json()["synced"] == 1
    assert len(c.get("/api/material/list").json()) == 1
    r = c.get("/api/stats/summary")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["user_summary"][0]["new_user"] == 3
    assert data["article_read"][0]["int_page_read_count"] == 10
    assert data["article_total"][0]["like_count"] == 4


def test_index_v2_boutique_ui(client):
    c, _ = client
    r = c.get("/")
    assert r.status_code == 200
    assert "prompt(" not in r.text
    assert "phone-content" in r.text
    assert "一键复制排版" in r.text
    assert "element-plus" in r.text
    assert "vue@3" in r.text
