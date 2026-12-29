"""示例插件：注册一个自定义排版主题「森林绿」，并演示发布前后钩子。"""
from __future__ import annotations


def register(registry):
    registry.register_theme("forest", {
        "name": "森林绿",
        "desc": "示例插件主题，清新绿色调",
        "accent": "#2f8f5b",
        "styles": {
            "body": "font-size:15px;line-height:1.8;color:#2f3b30;text-align:justify;",
            "h2": "font-size:18px;font-weight:bold;color:#2f8f5b;margin:1.8em 0 .8em;padding-left:10px;border-left:4px solid #2f8f5b;",
            "quote": "margin:1.2em 0;padding:10px 14px;border-left:4px solid #7cbf98;background:#f2faf5;color:#4b6353;",
        },
    })


def publish_before(task: dict) -> dict | None:
    """发布前钩子：标题为空时阻止发布。"""
    if not (task.get("article_title") or "").strip():
        return {"block": True, "reason": "标题为空，禁止发布"}
    return None


def publish_after(result: dict) -> None:
    """发布后钩子：记录发布结果（示例，仅打印）。"""
    print(f"[example_theme] 发布完成 task={result.get('task_id')} status={result.get('status')}")
