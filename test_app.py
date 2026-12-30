"""使用 mock 微信客户端验证完整发布闭环（不依赖真实公众号凭据）。"""
from __future__ import annotations

import io
import os
import re
import tempfile
from datetime import datetime, timedelta
from unittest.mock import MagicMock

from PIL import Image

import pytest
from fastapi.testclient import TestClient

# 在导入 main 之前指向临时数据库，避免污染工作目录
_TMP_DIR = tempfile.mkdtemp(prefix="wx_publish_test_")
_TMP_DB = os.path.join(_TMP_DIR, "test.db")
os.environ["WX_DB_PATH"] = _TMP_DB
os.environ["WX_UPLOAD_DIR"] = os.path.join(_TMP_DIR, "uploads")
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
    # 验证确实调用了微信群发接口，且参数正确：对所有用户、media_id 为同步后的素材
    fake.message.send_mass_article.assert_called_once()
    call_args = fake.message.send_mass_article.call_args
    assert call_args[0][0] is None and call_args[0][1] == "wx_news_001" and call_args[1]["is_to_all"] is True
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
    assert "Markdown" in r.text
    assert "一键排版优化" in r.text


def test_format_themes_markdown_and_optimize(client):
    c, _ = client
    r = c.get("/api/format/themes")
    assert r.status_code == 200
    assert {x["key"] for x in r.json() if x.get("builtin")} == {
        "simple", "tech", "literary", "finance", "business", "minimal",
        "fresh", "warm", "guofeng", "academic", "geek", "news",
        "editorial", "card", "note", "product", "health", "podcast", "legal", "kids",
    }

    r = c.post("/api/format/markdown", json={
        "content": "# 标题\n\n正文 **加粗**。\n\n> 引用\n\n![图](https://example.com/a.png)",
        "theme": "tech",
    })
    assert r.status_code == 200
    h = r.json()["html"]
    assert "color:#1677ff" in h and '<strong style="font-weight:bold;color:#0958d9;">加粗</strong>' in h
    bold_html = c.post("/api/format/markdown", json={
        "content": "这是 **加粗** 与 ** 空格加粗 ** 和 **加粗**文字"
    }).json()["html"]
    assert bold_html.count("<strong") == 3
    assert "<blockquote" in h and "<img" in h and "display:block" in h

    rich = c.post("/api/format/markdown", json={
        "content": "## 二级\n\n### 三级\n\n#### 四级\n\n**粗** *斜* [链](https://example.com)\n\n"
                   "- 无序一\n- 无序二\n\n1. 有序一\n\n> 引用文字\n\n"
                   "| 表头A | 表头B |\n| --- | --- |\n| 值1 | 值2 |\n\n"
                   "```python\nprint('hi')\n```\n\n`inline`",
        "theme": "tech",
    })
    assert rich.status_code == 200
    rh = rich.json()["html"]
    assert '<h2 style="font-size:18px;font-weight:bold;color:#1677ff;' in rh
    assert '<h3 style="font-size:16px;font-weight:bold;color:#1f2937;' in rh
    assert '<h4 style="font-size:15px;font-weight:bold;color:#1677ff;' in rh
    assert '<em style="font-style:italic;color:#0958d9;">斜</em>' in rh
    assert '<a href="https://example.com" style="color:#1677ff;text-decoration:underline;">链</a>' in rh
    assert '<ul style="margin:0 0 1.4em;padding-left:1.8em;list-style:disc;">' in rh
    assert '<ol style="margin:0 0 1.4em;padding-left:1.8em;list-style:decimal;">' in rh
    assert '<li style="margin:0 0 .45em;line-height:1.75;">' in rh
    assert '<p style="margin:0;font-size:14px;line-height:1.75;color:inherit;text-align:justify;">引用文字</p>' in rh
    assert '<table style="width:100%;border-collapse:collapse;margin:1.2em 0;font-size:13px;">' in rh
    assert '<th style="border:1px solid #d6e4ff;padding:6px 8px;background:#eef4ff;color:#0958d9;text-align:left;">' in rh
    assert '<td style="border:1px solid #d6e4ff;padding:6px 8px;color:#333b45;">' in rh
    assert '<pre style="background:#f5f8ff;' in rh
    assert '<code style="background:transparent;color:#1f2937;padding:0;font-size:13px;line-height:1.6;">print' in rh
    assert '<code style="background:#eef4ff;color:#0958d9;padding:2px 5px;border-radius:3px;font-size:14px;">inline</code>' in rh
    # 独立代码块后的段落也必须正常套用正文样式
    assert '<p style="margin:0 0 1.4em;font-size:15px;' in rh

    r = c.post("/api/format/optimize", json={
        "content": '<p class="MsoNormal" style="color:red;font-size:12pt">旧格式</p>',
        "theme": "literary",
    })
    assert r.status_code == 200
    opt = r.json()["html"]
    assert "MsoNormal" not in opt and "font-size:12pt" not in opt
    assert "line-height:2" in opt and "color:red" not in opt


def test_stable_token_and_error_translation(monkeypatch):
    from wechatpy.exceptions import WeChatClientException
    calls = []

    class FakeResp:
        def __init__(self, data):
            self._data = data
        def raise_for_status(self):
            pass
        def json(self):
            return self._data

    def fake_post(url, json=None, timeout=None):
        calls.append((url, dict(json or {})))
        if len(calls) == 1:
            return FakeResp({"errcode": 40001, "errmsg": "invalid credential"})
        return FakeResp({"access_token": "STABLE_TOKEN", "expires_in": 7200})

    monkeypatch.setattr(wx_module.requests, "post", fake_post)
    result = wx_module.fetch_stable_token("wxid", "secret")
    assert result["access_token"] == "STABLE_TOKEN"
    assert len(calls) == 2 and "stable_token" in calls[0][0]
    assert calls[1][1]["force_refresh"] is True

    msg = wx_module.wx_error_text(WeChatClientException(45015, "freq limit"))
    assert "群发次数" in msg and "45015" in msg
    msg2 = wx_module.wx_error_text(WeChatClientException(40164, "ip not in whitelist"))
    assert "白名单" in msg2


def test_article_version_history(client):
    c, _ = client
    aid = c.post("/api/article/save", json={"title": "初版", "content": "<p>第一段</p>"}).json()["id"]
    assert c.put(f"/api/article/{aid}", json={"title": "二版", "content": "<p>第一段</p><p>第二段</p>"}).status_code == 200
    assert c.put(f"/api/article/{aid}", json={"title": "三版", "content": "<p>第三段</p>"}).status_code == 200
    versions = c.get(f"/api/article/{aid}/versions").json()
    assert len(versions) == 3 and [v["version_no"] for v in versions] == [3, 2, 1]
    v1 = versions[-1]["id"]
    detail = c.get(f"/api/article/versions/{v1}?compare_to=0").json()
    assert detail["title"] == "初版" and any(d["type"] == "removed" for d in detail["diff"])
    r = c.post(f"/api/article/versions/{v1}/restore")
    assert r.status_code == 200 and "回退" in r.json()["msg"]
    assert c.get(f"/api/article/{aid}").json()["title"] == "初版"
    assert len(c.get(f"/api/article/{aid}/versions").json()) == 4


def test_multi_article_bundle(client):
    c, fake = client
    c.post("/api/config", json={"app_id": "wxid", "app_secret": "secret"})
    cover = c.post("/api/material/cover", files={"file": ("c.png", b"PNG", "image/png")}).json()["media_id"]
    items = [
        {"title": f"第{i}篇", "author": "作者", "content": f"<p>正文{i}</p>", "cover_media_id": cover}
        for i in range(1, 4)
    ]
    r = c.post("/api/bundle/save", json={"title": "多图文组合", "items": items})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    assert r.json()["count"] == 3
    r = c.put(f"/api/bundle/{bid}", json={"title": "多图文组合", "items": list(reversed(items))})
    assert r.status_code == 200
    assert c.get(f"/api/bundle/{bid}").json()["items"][0]["title"] == "第3篇"

    assert c.post(f"/api/bundle/sync/{bid}").status_code == 200
    sent = fake.material.add_articles.call_args[0][0]
    assert len(sent) == 3 and sent[0]["title"] == "第3篇"
    r = c.post("/api/publish/create", json={"bundle_id": bid})
    assert r.status_code == 200 and r.json()["wx_msg_id"] == "10000001"
    rec = c.get("/api/publish/list").json()[0]
    assert rec["bundle_id"] == bid and rec["status"] == 1 and rec["article_title"] == "多图文组合"


def test_stats_sync_ranking_and_best_time(client):
    c, fake = client
    c.post("/api/config", json={"app_id": "wxid", "app_secret": "secret"})
    aid = c.post("/api/article/save", json={"title": "数据测试", "content": "<p>x</p>", "cover_media_id": "c1"}).json()["id"]
    assert c.post(f"/api/article/sync/{aid}").status_code == 200
    r = c.post("/api/publish/create", json={"article_id": aid})
    assert r.status_code == 200
    fake.datacube.get_article_total.return_value = [{
        "msgid": 10000001, "title": "数据测试",
        "details": [{"ref_date": "2026-01-01", "int_page_read_count": 120,
                     "like_count": 8, "share_count": 12, "add_to_fav_count": 5}]
    }]
    r = c.post("/api/stats/sync_articles")
    assert r.status_code == 200 and r.json()["updated"] == 1
    rec = c.get("/api/publish/list").json()[0]
    assert rec["read_count"] == 120 and rec["share_count"] == 12 and rec["share_rate"] == 10.0
    rank = c.get("/api/stats/ranking?sort_by=share_rate").json()
    assert len(rank) == 1 and rank[0]["read_count"] == 120
    best = c.get("/api/stats/best_time").json()
    assert best["sample_count"] == 1 and "周" in best["recommendation"]


def test_custom_template_crud_and_render(client):
    c, _ = client
    themes = c.get("/api/format/themes").json()
    builtins = [t for t in themes if t.get("builtin")]
    assert len(builtins) == 20

    payload = {
        "key": "weekly_blue", "name": "蓝色周报", "desc": "团队周报", "accent": "#0958d9",
        "base": "tech",
        "styles": {"body": "font-size:16px;line-height:1.9;color:#2c3e50;text-align:justify;",
                   "h1": "font-size:21px;font-weight:bold;color:#0958d9;margin:1.7em 0 .8em;",
                   "h2": "font-size:18px;font-weight:bold;color:#0958d9;border-left:4px solid #0958d9;",
                   "strong": "font-weight:bold;color:#0958d9;",
                   "a": "color:#0958d9;text-decoration:underline;"}
    }
    r = c.post("/api/format/templates", json=payload)
    assert r.status_code == 200, r.text
    created_styles = r.json()["styles"]
    assert created_styles["p"]  # 继承 tech 的段落样式
    assert created_styles["a"] == "color:#0958d9;text-decoration:underline;"
    assert any(t["key"] == "weekly_blue" for t in c.get("/api/format/themes").json())

    detail = c.get("/api/format/themes/weekly_blue").json()
    assert detail["builtin"] is False and "0958d9" in detail["styles"]["h2"]

    html = c.post("/api/format/markdown", json={"content": "# 标题\n\n**加粗** [链接](https://example.com)", "theme": "weekly_blue"}).json()["html"]
    assert "font-size:16px;line-height:1.9" in html and "color:#0958d9" in html
    assert '<strong style="font-weight:bold;color:#0958d9;">加粗</strong>' in html
    assert '<a href="https://example.com" style="color:#0958d9;text-decoration:underline;">链接</a>' in html

    opt = c.post("/api/format/optimize", json={"content": "<p>旧段落</p>", "theme": "weekly_blue"}).json()["html"]
    assert "color:#2c3e50" in opt

    r = c.put("/api/format/templates/weekly_blue", json={**payload, "name": "蓝色周报 v2"})
    assert r.status_code == 200 and r.json()["name"] == "蓝色周报 v2"
    assert c.get("/api/format/themes/weekly_blue").json()["name"] == "蓝色周报 v2"

    assert c.post("/api/format/templates", json={**payload, "key": "tech"}).status_code == 400
    assert c.post("/api/format/templates", json={**payload, "styles": {"unknown": "color:red;"}}).status_code == 400
    assert c.delete("/api/format/templates/weekly_blue").status_code == 200
    assert c.get("/api/format/themes/weekly_blue").status_code == 404


def test_legacy_template_fallback_and_rich_elements():
    from formatter import get_theme, optimize_html

    legacy = {"accent": "#123456", "h2": "font-size:18px;color:#654321;margin:1em 0;",
              "h3": "font-size:16px;color:#654321;margin:1em 0;"}
    resolved = get_theme("legacy", custom=legacy)
    assert resolved["h1"] == legacy["h2"] and resolved["h4"] == legacy["h3"]
    assert resolved["a"] == "color:#123456;text-decoration:underline;"

    html = optimize_html(
        '<h1>大标题</h1><h2>中标题</h2><h4>小标题</h4><strong>粗</strong><em>斜</em>'
        '<a href="https://example.com">链</a><ul><li>项</li></ul><ol><li>项</li></ol>'
        '<figure><img src="https://example.com/a.png"><figcaption>图注</figcaption></figure>'
        '<table><tr><th>表头</th><td>单元格</td></tr></table>',
        "fresh",
    )
    assert '<h1 style="font-size:21px;font-weight:bold;color:#17a673;' in html
    assert '<h4 style="font-size:15px;font-weight:bold;color:#2a8f68;' in html
    assert '<strong style="font-weight:bold;color:#118257;">粗</strong>' in html
    assert '<em style="font-style:italic;color:#17a673;">斜</em>' in html
    assert '<a href="https://example.com" style="color:#17a673;text-decoration:underline;">链</a>' in html
    assert '<ul style="margin:0 0 1.5em;padding-left:1.8em;list-style:disc;">' in html
    assert '<figcaption style="font-size:12px;color:#7fa18f;text-align:center;line-height:1.6;margin:-5px 0 1.4em;">图注</figcaption>' in html
    assert '<th style="border:1px solid #b9e5d2;padding:6px 8px;background:#eaf8f1;color:#118257;text-align:left;">表头</th>' in html
    assert '<td style="border:1px solid #c9ebdd;padding:6px 8px;color:#33403a;">单元格</td>' in html


def test_template_schema_and_json_import(client):
    c, _ = client
    schema = c.get("/api/format/schema").json()
    assert schema["$defs"]["template"]["required"] == ["key", "name"]
    props = schema["$defs"]["template"]["properties"]
    assert {"h1", "strong", "em", "a", "ul", "ol", "li", "figcaption", "table", "th", "td"} <= set(props["styles"]["properties"])
    assert {"simple", "tech", "business", "guofeng", "geek", "news"} <= set(props["base"]["enum"])
    assert len(schema["examples"]) >= 2

    r = c.post("/api/format/templates/import", json=schema["examples"])
    assert r.status_code == 200, r.text
    assert set(r.json()["created"]) == {e["key"] for e in schema["examples"]}
    html = c.post("/api/format/markdown", json={"content": "# 标题", "theme": "weekly_blue"}).json()["html"]
    assert "color:#0958d9" in html

    # 同 key 覆盖更新；replace=false 跳过
    updated = {**schema["examples"][0], "name": "蓝色周报 v3"}
    r = c.post("/api/format/templates/import?replace=false", json=updated)
    assert r.json()["updated"] == [] and r.json()["created"] == []
    r = c.post("/api/format/templates/import", json=updated)
    assert r.json()["updated"] == ["weekly_blue"]
    assert c.get("/api/format/themes/weekly_blue").json()["name"] == "蓝色周报 v3"

    assert c.post("/api/format/templates/import", json={"key": "tech", "name": "非法"}).status_code == 400
    assert c.post("/api/format/templates/import", json={"key": "bad key", "name": "非法"}).status_code == 400


def test_ai_assistant_local_fallback(client):
    c, _ = client
    # 未配置 AI 接口时走本地降级
    r = c.post("/api/ai/titles", json={"topic": "写作", "n": 3})
    assert r.status_code == 200 and len(r.json()["titles"]) == 3
    r = c.post("/api/ai/summarize", json={"content": "<p>" + "很长的正文内容" * 30 + "</p>", "limit": 20})
    assert r.status_code == 200 and len(r.json()["summary"]) <= 20
    r = c.post("/api/ai/proofread", json={"content": "请登陆帐号后做为其更新"})
    data = r.json()
    assert data["fixed"] != "请登陆帐号后做为其更新" and any(e["type"] == "错别字" for e in data["errors"])
    r = c.post("/api/ai/polish", json={"content": "<p>测试正文</p>"})
    assert r.status_code == 200


def test_platform_adapt_and_sync(client):
    c, _ = client
    c.post("/api/config", json={"app_id": "wxid", "app_secret": "secret"})
    aid = c.post("/api/article/save", json={
        "title": "跨平台文章", "content": "<h2>小标题</h2><p>这是<strong>加粗</strong>正文。</p><blockquote><p>引用</p></blockquote>"
    }).json()["id"]
    platforms = c.get("/api/platform/list").json()
    assert {p["key"] for p in platforms} == {"zhihu", "xiaohongshu", "weibo"}

    r = c.post("/api/platform/adapt", json={"article_id": aid, "platform": "zhihu"})
    assert r.status_code == 200
    assert "## 小标题" in r.json()["content"] and "**加粗**" in r.json()["content"]

    r = c.post("/api/platform/sync", json={"article_id": aid, "platform": "weibo"})
    assert r.status_code == 200 and r.json()["status"] == "success"
    recs = c.get("/api/platform/records?article_id=" + str(aid)).json()
    assert len(recs) == 1 and recs[0]["platform"] == "weibo"


def test_plugin_theme_and_publish_hook(client, monkeypatch):
    import main
    c, _ = client
    # 插件注册的 forest 主题应出现在主题列表
    themes = c.get("/api/format/themes").json()
    forest = next((t for t in themes if t.get("from_plugin") and t["key"] == "forest"), None)
    assert forest is not None and forest["name"] == "森林绿"
    # 套用插件主题渲染
    html = c.post("/api/format/markdown", json={"content": "# 标题", "theme": "forest"}).json()["html"]
    assert "color:#2f8f5b" in html

    # 发布前钩子：标题为空阻止发布
    c.post("/api/config", json={"app_id": "wxid", "app_secret": "secret"})
    aid = c.post("/api/article/save", json={"title": "", "content": "<p>x</p>"}).json()["id"]
    assert c.post(f"/api/article/sync/{aid}").status_code == 400  # 标题为空同步也拦截
    # 有标题的文章，钩子放行，但未同步微信素材仍会失败（验证钩子不阻断正常路径）
    aid2 = c.post("/api/article/save", json={"title": "正常", "content": "<p>x</p>", "cover_media_id": "c1"}).json()["id"]
    assert c.post(f"/api/article/sync/{aid2}").status_code == 200
    r = c.post("/api/publish/create", json={"article_id": aid2})
    assert r.status_code == 200


def _png_bytes(width=4, height=3):
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (10, 20, 30)).save(buf, format="PNG")
    return buf.getvalue()


def test_manual_mode_settings_and_content_check(client):
    c, _ = client
    assert c.get("/api/settings").json()["mode"] == "manual"
    r = c.post("/api/settings", json={"mode": "api"})
    assert r.status_code == 200 and r.json()["mode"] == "api"
    assert c.get("/api/settings").json()["mode"] == "api"
    assert c.post("/api/settings", json={"mode": "bad"}).status_code == 400
    c.post("/api/settings", json={"mode": "manual"})

    r = c.post("/api/content/check", json={
        "title": "", "digest": "", "content": "<p>最佳第一，欢迎登陆。</p><img src='/uploads/a.png'>"
    })
    assert r.status_code == 200
    data = r.json()
    codes = {it["code"] for it in data["issues"]}
    assert {"title_empty", "digest_empty", "typo", "sensitive_word", "local_image"} <= codes
    assert any(it.get("blocking") for it in data["issues"])
    assert data["stats"]["images"] == 1 and data["stats"]["local_images"] == 1
    assert data["images"][0]["kind"] == "local"

    empty = c.post("/api/content/check", json={"title": "标题", "content": ""}).json()
    assert any(it["code"] == "empty" and it.get("blocking") for it in empty["issues"])


def test_local_image_library_dedup_and_delete(client):
    c, _ = client
    png = _png_bytes()
    r = c.post("/api/local-images/upload", files={"file": ("one.png", png, "image/png")})
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["width"] == 4 and first["height"] == 3 and first["size"] == len(png)
    assert first["url"].startswith("/uploads/")

    r2 = c.post("/api/local-images/upload", files={"file": ("again.png", png, "image/png")})
    assert r2.status_code == 200 and r2.json()["id"] == first["id"]
    assert len(c.get("/api/local-images").json()) == 1
    assert c.get(first["url"]).status_code == 200

    bad = c.post("/api/local-images/upload", files={"file": ("bad.png", b"not image", "image/png")})
    assert bad.status_code == 400
    assert c.delete(f"/api/local-images/{first['id']}").status_code == 200
    assert c.get("/api/local-images").json() == []
    assert c.delete(f"/api/local-images/{first['id']}").status_code == 404


def test_manual_publish_tasks_reminders_and_ics(client):
    c, _ = client
    aid = c.post("/api/article/save", json={
        "title": "手动发布图文", "tags": "运营,周报", "content": "<p>正文</p>"
    }).json()["id"]
    assert c.get("/api/article/list?q=手动发布").json()[0]["id"] == aid
    assert c.get("/api/article/list?tag=周报").json()[0]["id"] == aid
    assert c.get("/api/article/list?tag=不存在").json() == []

    plan = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    r = c.post("/api/manual-publish/create", json={
        "article_id": aid, "plan_time": plan, "remind_before": 20, "note": "记得准备封面"
    })
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["title"] == "手动发布图文" and task["remind_before"] == 20
    assert isinstance(task["checklist"], list)
    assert len(c.get("/api/manual-publish/list").json()) == 1
    assert len(c.get("/api/manual-publish/upcoming").json()) == 1

    ics = c.get("/api/manual-publish/ics")
    assert ics.status_code == 200
    assert "BEGIN:VEVENT" in ics.text and "TRIGGER:-PT20M" in ics.text
    assert "SUMMARY:" in ics.text and "text/calendar" in ics.headers["content-type"]

    r = c.put(f"/api/manual-publish/{task['id']}", json={"remind_before": 5, "title": "改名图文"})
    assert r.status_code == 200 and r.json()["task"]["remind_before"] == 5
    assert r.json()["task"]["title"] == "改名图文"

    r = c.post(f"/api/manual-publish/{task['id']}/complete", json={
        "published_url": "https://mp.weixin.qq.com/s/abc", "note": "已发布"
    })
    assert r.status_code == 200 and r.json()["task"]["status"] == 1
    assert r.json()["task"]["actual_time"]
    assert c.get("/api/manual-publish/ics").text.count("BEGIN:VEVENT") == 0
    assert c.delete(f"/api/manual-publish/{task['id']}").status_code == 200
    assert c.delete(f"/api/manual-publish/{task['id']}").status_code == 404


def test_ai_config_save_and_structured_polish(client, monkeypatch):
    c, _ = client
    r = c.post("/api/ai/config", json={
        "base_url": "https://api.example.com/v1", "api_key": "sk-secret-1234", "model": "demo-model"
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["configured"] is True and data["has_key"] is True
    assert "sk-secret-1234" not in r.text
    assert data["key_hint"].endswith("1234")
    cfg = c.get("/api/ai/config").json()
    assert cfg["base_url"] == "https://api.example.com/v1" and cfg["model"] == "demo-model"
    assert c.post("/api/ai/config", json={"base_url": "ftp://bad", "model": "x"}).status_code == 400

    local = c.post("/api/ai/polish", json={"content": "<p>原段落</p>", "structured": True}).json()
    assert local["html"] is None

    class FakeAssistant:
        def chat(self, messages, **kwargs):
            return "[1] 润色后的段落\n[2] 润色后的标题"

    import ai as ai_module
    monkeypatch.setattr(ai_module, "_ai_config", lambda db=None: FakeAssistant())
    r = c.post("/api/ai/polish", json={
        "content": "<p>原段落</p><h2>原标题</h2><p><img src='https://x/a.png'></p>", "structured": True
    })
    assert r.status_code == 200
    html = r.json()["html"]
    assert "润色后的段落" in r.json()["content"] and "润色后的标题" in html
    assert "<h2" in html and "<img" in html


def test_access_password_and_webhook_validation(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(main, "ACCESS_PASSWORD", "let-me-in")
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/settings").status_code == 401
    assert c.get("/api/settings", headers={"X-Access-Password": "wrong"}).status_code == 401
    ok = c.get("/api/settings", headers={"X-Access-Password": "let-me-in"})
    assert ok.status_code == 200 and ok.json()["mode"] == "manual"

    import cross_platform
    assert cross_platform.validate_webhook_url("https://example.com/hook") == "https://example.com/hook"
    for url in ("http://127.0.0.1/hook", "http://localhost:8000/x", "http://169.254.169.254/latest"):
        with pytest.raises(ValueError):
            cross_platform.validate_webhook_url(url)
    with pytest.raises(ValueError):
        cross_platform.validate_webhook_url("ftp://example.com/hook")


def test_expanded_style_keys_render_all_wechat_elements(client):
    from formatter import STYLE_KEYS

    c, _ = client
    assert len(STYLE_KEYS) == 44
    schema = c.get("/api/format/schema").json()
    assert set(schema["$defs"]["template"]["properties"]["styles"]["properties"]) == set(STYLE_KEYS)
    assert len(schema["$defs"]["template"]["properties"]["base"]["enum"]) == 20
    assert len(schema["examples"]) >= 3

    # 所有新增样式项均能保存并在正文中生效
    custom = {
        **{k: f"color:#123456;" for k in STYLE_KEYS if k != "accent"},
        "body": "font-size:15px;line-height:1.8;color:#222222;text-align:justify;",
        "mark": "background:#ffff00;color:#000000;",
        "strike": "text-decoration:line-through;color:#777777;",
        "section": "margin:1em 0;padding:10px;background:#eef4ff;",
        "caption": "font-size:12px;color:#999999;",
        "li_ul": "list-style:circle;color:#111111;",
        "li_ol": "list-style:lower-alpha;color:#222222;",
    }
    r = c.post("/api/format/templates", json={
        "key": "all_elements", "name": "全要素", "accent": "#123456", "base": "card", "styles": custom
    })
    assert r.status_code == 200, r.text
    assert set(r.json()["styles"]) == set(STYLE_KEYS)

    md = ("##### 五级\n\n###### 六级\n\n~~删~~ ==亮== x^2^ H~2~O <u>划</u> "
          "<small>小</small> <kbd>K</kbd> [链](https://example.com)\n\n"
          "> 引用 [链](https://example.com)\n\n"
          "- 一\n  - 二\n    1. 三\n\n1. 顶层有序\n\n"
          "| A | B |\n| --- | --- |\n| 1 | 2 |\n\n"
          "<figure><img src='https://example.com/a.png'><figcaption>注</figcaption></figure>\n\n"
          "<table><caption>表注</caption><tr><th>表头</th><td>值</td></tr></table>\n\n"
          "<dl><dt>词</dt><dd>义</dd></dl>\n\n<section>卡片</section>\n\n<video src='https://example.com/v.mp4'></video>")
    h = c.post("/api/format/markdown", json={"content": md, "theme": "all_elements"}).json()["html"]
    for fragment in [
        '<h5 style="color:#123456;">', '<h6 style="color:#123456;">',
        '<s style="text-decoration:line-through;color:#777777;">',
        '<mark style="background:#ffff00;color:#000000;">',
        '<sup style="color:#123456;">', '<sub style="color:#123456;">',
        '<u style="color:#123456;">', '<small style="color:#123456;">',
        '<kbd style="color:#123456;">', '<blockquote style="color:#123456;">',
        '<a style="color:#123456;">', '<ul style="color:#123456;">',
        '<ol style="color:#123456;">', '<li style="color:#123456;">',
        '<figure style="color:#123456;">', '<figcaption style="color:#123456;">',
        '<caption style="font-size:12px;color:#999999;">', '<tr style="color:#123456;">',
        '<dl style="color:#123456;">', '<dt style="color:#123456;">',
        '<dd style="color:#123456;">',
    ]:
        assert fragment in h, fragment
    assert re.search(r"<video[^>]*style=\"color:#123456;\"", h)
    # 内层 section 用 section 样式，最外层容器用 body 样式
    assert h.startswith('<section style="font-size:15px;line-height:1.8;color:#222222;text-align:justify;">')
    assert '<section style="margin:1em 0;padding:10px;background:#eef4ff;">' in h
    # 嵌套列表使用 li_ul / li_ol
    assert '<ul style="list-style:circle;color:#111111;">' in h
    assert '<ol style="list-style:lower-alpha;color:#222222;">' in h
    assert c.post("/api/format/templates", json={
        "key": "bad_style", "name": "非法", "styles": {"unknown": "color:red;"}
    }).status_code == 400
    assert c.delete("/api/format/templates/all_elements").status_code == 200


def test_new_builtin_themes_and_schema_examples(client):
    c, _ = client
    schema = c.get("/api/format/schema").json()
    for item in schema["examples"]:
        assert item["key"] not in {t["key"] for t in c.get("/api/format/themes").json() if t["builtin"]}
    r = c.post("/api/format/templates/import", json=schema["examples"])
    assert r.status_code == 200, r.text
    assert set(r.json()["created"]) == {e["key"] for e in schema["examples"]}
    h = c.post("/api/format/markdown", json={"content": "==重点==", "theme": "reading_card"}).json()["html"]
    assert "background:#fef08a;" in h

    for key in ("editorial", "card", "note", "product", "health", "podcast", "legal", "kids"):
        detail = c.get("/api/format/themes/" + key)
        assert detail.status_code == 200, key
        styles = detail.json()["styles"]
        assert set(styles) == set(schema["$defs"]["template"]["properties"]["styles"]["properties"])
        assert styles["mark"] and styles["section"]
        rendered = c.post("/api/format/markdown", json={
            "content": "# 标题\n\n==高亮== <section>卡片</section>", "theme": key
        }).json()["html"]
        assert "<h1" in rendered and "<mark" in rendered and "<section" in rendered


def test_legacy_custom_template_h5_h6_fallback():
    from formatter import get_theme

    legacy = {"h2": "font-size:18px;color:#654321;", "h3": "font-size:16px;color:#654321;"}
    resolved = get_theme("legacy", custom=legacy)
    assert resolved["h1"] == resolved["h2"]
    assert resolved["h4"] == resolved["h3"]
    assert resolved["h5"] == resolved["h4"]
    assert resolved["h6"] == resolved["h4"]
