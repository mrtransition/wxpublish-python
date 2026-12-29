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
    assert {"simple", "tech", "literary", "finance"} <= {x["key"] for x in r.json()}

    r = c.post("/api/format/markdown", json={
        "content": "# 标题\n\n正文 **加粗**。\n\n> 引用\n\n![图](https://example.com/a.png)",
        "theme": "tech",
    })
    assert r.status_code == 200
    h = r.json()["html"]
    assert "color:#1677ff" in h and "<strong>加粗</strong>" in h
    bold_html = c.post("/api/format/markdown", json={
        "content": "这是 **加粗** 与 ** 空格加粗 ** 和 **加粗**文字"
    }).json()["html"]
    assert bold_html.count("<strong>") == 3
    assert "<blockquote" in h and "<img" in h and "display:block" in h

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
    assert {t["key"] for t in builtins} == {"simple", "tech", "literary", "finance"}

    payload = {
        "key": "weekly_blue", "name": "蓝色周报", "desc": "团队周报", "accent": "#0958d9",
        "base": "tech",
        "styles": {"body": "font-size:16px;line-height:1.9;color:#2c3e50;text-align:justify;",
                   "h2": "font-size:18px;font-weight:bold;color:#0958d9;border-left:4px solid #0958d9;"}
    }
    r = c.post("/api/format/templates", json=payload)
    assert r.status_code == 200, r.text
    assert r.json()["styles"]["p"]  # 继承 tech 的段落样式
    assert any(t["key"] == "weekly_blue" for t in c.get("/api/format/themes").json())

    detail = c.get("/api/format/themes/weekly_blue").json()
    assert detail["builtin"] is False and "0958d9" in detail["styles"]["h2"]

    html = c.post("/api/format/markdown", json={"content": "# 标题\n\n**加粗**", "theme": "weekly_blue"}).json()["html"]
    assert "font-size:16px;line-height:1.9" in html and "color:#0958d9" in html and "<strong>加粗</strong>" in html

    opt = c.post("/api/format/optimize", json={"content": "<p>旧段落</p>", "theme": "weekly_blue"}).json()["html"]
    assert "color:#2c3e50" in opt

    r = c.put("/api/format/templates/weekly_blue", json={**payload, "name": "蓝色周报 v2"})
    assert r.status_code == 200 and r.json()["name"] == "蓝色周报 v2"
    assert c.get("/api/format/themes/weekly_blue").json()["name"] == "蓝色周报 v2"

    assert c.post("/api/format/templates", json={**payload, "key": "tech"}).status_code == 400
    assert c.post("/api/format/templates", json={**payload, "styles": {"unknown": "color:red;"}}).status_code == 400
    assert c.delete("/api/format/templates/weekly_blue").status_code == 200
    assert c.get("/api/format/themes/weekly_blue").status_code == 404


def test_template_schema_and_json_import(client):
    c, _ = client
    schema = c.get("/api/format/schema").json()
    assert schema["$defs"]["template"]["required"] == ["key", "name"]
    assert len(schema["examples"]) >= 2

    r = c.post("/api/format/templates/import", json=schema["examples"])
    assert r.status_code == 200, r.text
    assert set(r.json()["created"]) == {"weekly_blue", "warm_essay"}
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
