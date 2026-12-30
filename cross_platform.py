"""跨平台同步：内容适配导出 + 多平台发布状态 + 可选 Webhook 推送。

说明：知乎/小红书/微博的开放接口对个人开发者权限有限，本模块提供：
1) 各平台格式适配（HTML → 知乎 Markdown、小红书图文、微博纯文本）
2) 发布状态统一记录（本地 SQLite，可对接后续开放接口）
3) 可选 Webhook 回调（发布后把内容推送到自定义地址，便于接入 RPA / 第三方同步）
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
from datetime import datetime
from urllib.parse import urlparse

import requests


def _plain_text(html: str) -> str:
    text = re.sub(r"<[^>]+>", "", html or "")
    text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _markdown_text(html: str) -> str:
    """HTML → 知乎兼容的 Markdown 正文。"""
    t = html or ""
    # 先转换行内元素（粗体/斜体/链接/图片），避免后续去标签时丢失
    t = re.sub(r"<strong[^>]*>(.*?)</strong>", r"**\1**", t, flags=re.S | re.I)
    t = re.sub(r"<b[^>]*>(.*?)</b>", r"**\1**", t, flags=re.S | re.I)
    t = re.sub(r"<em[^>]*>(.*?)</em>", r"*\1*", t, flags=re.S | re.I)
    t = re.sub(r'<img[^>]*src=["\']([^"\']+)["\'][^>]*>', r"\n![](\1)\n", t, flags=re.I)
    t = re.sub(r'<a[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', r"[\2](\1)", t, flags=re.S | re.I)
    # 块级元素
    for lvl in (1, 2, 3, 4):
        t = re.sub(rf"<h{lvl}[^>]*>(.*?)</h{lvl}>", lambda m, n=lvl: f"\n\n{'#' * n} {_plain_text(m.group(1))}\n", t, flags=re.S | re.I)
    t = re.sub(r"<p[^>]*>(.*?)</p>", lambda m: f"\n\n{_plain_text(m.group(1))}\n", t, flags=re.S | re.I)
    t = re.sub(r"<blockquote[^>]*>(.*?)</blockquote>", lambda m: "\n\n" + "\n".join(f"> {ln}" for ln in _plain_text(m.group(1)).splitlines()) + "\n", t, flags=re.S | re.I)
    t = re.sub(r"<li[^>]*>(.*?)</li>", lambda m: f"- {_plain_text(m.group(1))}", t, flags=re.S | re.I)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def _xiaohongshu_text(html: str) -> str:
    """HTML → 小红书笔记正文（支持 emoji 与话题标签原样保留）。"""
    t = html or ""
    t = re.sub(r"<br\s*/?>", "\n", t, flags=re.I)
    t = re.sub(r"</(p|h[1-6]|div|li|blockquote)>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = re.sub(r"&nbsp;", " ", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


# 平台适配器注册表
ADAPTERS = {
    "zhihu": {"name": "知乎", "format": "markdown", "fn": _markdown_text},
    "xiaohongshu": {"name": "小红书", "format": "text", "fn": _xiaohongshu_text},
    "weibo": {"name": "微博", "format": "text", "fn": _plain_text},
}


def list_platforms() -> list[dict]:
    return [{"key": k, "name": v["name"], "format": v["format"]} for k, v in ADAPTERS.items()]


def adapt(platform: str, html: str) -> str:
    """把公众号正文 HTML 适配为指定平台的内容。"""
    if platform not in ADAPTERS:
        raise ValueError(f"不支持的平台：{platform}")
    return ADAPTERS[platform]["fn"](html)


def _is_private_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return True
    return False


def validate_webhook_url(url: str) -> str:
    """仅允许公网 http/https 地址，默认拦截内网/本机地址（SSRF 防护）。"""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Webhook 地址必须是合法的 http/https 地址")
    allow_private = os.environ.get("WX_ALLOW_PRIVATE_WEBHOOK", "").lower() in ("1", "true", "yes")
    if not allow_private and _is_private_host(parsed.hostname):
        raise ValueError("Webhook 地址不能指向本机或内网地址；如确需本地回调，可设置 WX_ALLOW_PRIVATE_WEBHOOK=1")
    return parsed.geturl()


def push_webhook(url: str, payload: dict, timeout: int = 15) -> dict:
    """把内容推送到自定义 Webhook（POST JSON）。"""
    safe_url = validate_webhook_url(url)
    resp = requests.post(safe_url, json=payload, timeout=timeout)
    resp.raise_for_status()
    return {"status": resp.status_code}
