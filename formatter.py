"""公众号排版主题库、Markdown 转换与一键排版优化。

输出均为带内联样式的 HTML，保证「一键复制排版」粘贴到公众号后台时零失真。
"""
from __future__ import annotations

import html
import re

from markdown_it import MarkdownIt

THEMES: dict[str, dict] = {
    "simple": {
        "name": "简约",
        "desc": "干净留白，适合随笔与日常记录",
        "body": "font-size:15px;line-height:1.75;color:#3f3f3f;text-align:justify;letter-spacing:.5px;",
        "p": "margin:0 0 1.5em;",
        "h2": "font-size:18px;font-weight:bold;color:#191919;line-height:1.5;margin:1.8em 0 .8em;padding-left:10px;border-left:3px solid #333;",
        "h3": "font-size:16px;font-weight:bold;color:#333;line-height:1.5;margin:1.5em 0 .6em;",
        "quote": "margin:1.2em 0;padding:10px 14px;border-left:4px solid #999;background:#fafafa;color:#666;",
        "img": "max-width:100%;display:block;margin:12px auto;border-radius:4px;",
        "hr": "border:none;border-top:1px solid #e8e8e8;margin:1.8em 0;",
        "code": "background:#f5f5f5;padding:2px 5px;border-radius:3px;font-size:14px;",
        "pre": "background:#f7f7f7;padding:12px;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.6;",
        "accent": "#333333",
    },
    "tech": {
        "name": "科技",
        "desc": "清爽蓝调，适合产品、技术与干货",
        "body": "font-size:15px;line-height:1.8;color:#333b45;text-align:justify;letter-spacing:.3px;",
        "p": "margin:0 0 1.4em;",
        "h2": "font-size:18px;font-weight:bold;color:#1677ff;line-height:1.5;margin:1.8em 0 .8em;padding-bottom:6px;border-bottom:2px solid #1677ff;",
        "h3": "font-size:16px;font-weight:bold;color:#1f2937;line-height:1.5;margin:1.5em 0 .6em;",
        "quote": "margin:1.2em 0;padding:12px 14px;border-left:4px solid #1677ff;background:#f0f7ff;color:#4b5563;",
        "img": "max-width:100%;display:block;margin:14px auto;border-radius:6px;",
        "hr": "border:none;border-top:1px dashed #91caff;margin:1.8em 0;",
        "code": "background:#eef4ff;color:#0958d9;padding:2px 5px;border-radius:3px;font-size:14px;",
        "pre": "background:#f5f8ff;padding:12px;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.6;",
        "accent": "#1677ff",
    },
    "literary": {
        "name": "文艺",
        "desc": "温润米色，适合散文、书评与生活美学",
        "body": "font-size:15px;line-height:2;color:#4a423c;text-align:justify;letter-spacing:1px;",
        "p": "margin:0 0 1.6em;",
        "h2": "font-size:18px;font-weight:bold;color:#8c6d52;line-height:1.6;margin:2em 0 .9em;text-align:center;letter-spacing:2px;",
        "h3": "font-size:16px;font-weight:bold;color:#6b5544;line-height:1.6;margin:1.6em 0 .7em;",
        "quote": "margin:1.4em 0;padding:12px 18px;border-left:2px solid #c9a98c;background:#fbf7f2;color:#7a6a5c;font-style:italic;",
        "img": "max-width:100%;display:block;margin:16px auto;border-radius:2px;",
        "hr": "border:none;border-top:1px solid #e5d8c8;margin:2em auto;width:60%;",
        "code": "background:#f5efe8;color:#8c6d52;padding:2px 5px;border-radius:3px;font-size:14px;",
        "pre": "background:#faf6f0;padding:12px;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.7;",
        "accent": "#8c6d52",
    },
    "finance": {
        "name": "财经",
        "desc": "沉稳克制，适合行业分析与观点评论",
        "body": "font-size:15px;line-height:1.75;color:#2f3640;text-align:justify;letter-spacing:.3px;",
        "p": "margin:0 0 1.5em;",
        "h2": "font-size:18px;font-weight:bold;color:#1a3b5c;line-height:1.5;margin:1.8em 0 .8em;padding-left:10px;border-left:4px solid #1a3b5c;",
        "h3": "font-size:16px;font-weight:bold;color:#2c4c6b;line-height:1.5;margin:1.5em 0 .6em;",
        "quote": "margin:1.2em 0;padding:10px 14px;border-left:4px solid #b48a4e;background:#faf8f3;color:#5c5346;",
        "img": "max-width:100%;display:block;margin:12px auto;",
        "hr": "border:none;border-top:1px solid #d9e0e8;margin:1.8em 0;",
        "code": "background:#f0f2f5;padding:2px 5px;border-radius:3px;font-size:14px;",
        "pre": "background:#f5f7fa;padding:12px;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.6;",
        "accent": "#1a3b5c",
    },
}

_MD = MarkdownIt("commonmark", {"html": True, "linkify": True, "breaks": True})


STYLE_KEYS = ("body", "p", "h2", "h3", "quote", "img", "hr", "code", "pre", "accent")
"""可自定义样式项说明：body=外层容器正文、p=段落、h2=标题、h3=小标题、
quote=引用、img=图片、hr=分割线、code=行内代码、pre=代码块、accent=主题强调色。"""


def theme_list() -> list[dict]:
    return [{"key": k, "name": v["name"], "desc": v["desc"], "accent": v["accent"], "builtin": True}
            for k, v in THEMES.items()]


def get_theme(theme: str | dict | None = None, custom: dict | None = None) -> dict:
    """解析主题：优先自定义字典/自定义模板 styles，其次内置主题，缺失项用简约主题补全。"""
    base = dict(THEMES["simple"])
    if isinstance(theme, dict):
        base.update({k: v for k, v in theme.items() if k in STYLE_KEYS and v})
        return base
    if isinstance(theme, str) and theme in THEMES:
        base.update(THEMES[theme])
        return base
    if custom:
        base.update({k: v for k, v in custom.items() if k in STYLE_KEYS and v})
    return base


def _attrs(style: str) -> str:
    return f' style="{style}"'


def _normalize_emphasis(text: str) -> str:
    """兼容 ** 加粗 ** / * 斜体 * 这类带空格的常见写法，逐个处理成对标记。"""
    # 只处理紧邻空格的开闭 ** ... **，用前瞻禁止跨越中间另一个 **
    text = re.sub(r"(\*\*)\s+(?=\S)((?:[^*\n]|\*(?!\*))+?)\s+\1", r"\1\2\1", text)
    # 处理开头/结尾只有一侧带空格的情况：** 加粗** 或 **加粗 **
    text = re.sub(r"(\*\*)\s+(?=\S)((?:[^*\n]|\*(?!\*))+?)\1", r"\1\2\1", text)
    text = re.sub(r"(\*\*)((?:(?!\*\*)[^\n]*?\S))\s+\1", r"\1\2\1", text)
    text = re.sub(r"(?<!\*)(\*)\s+(?=\S)([^*\n]+?)\s+\1(?!\*)", r"\1\2\1", text)
    return text


def markdown_to_wechat_html(text: str, theme: str | dict = "simple", custom: dict | None = None) -> str:
    """Markdown → 公众号规范的内联样式 HTML（可直接同步或复制粘贴）。"""
    raw = _MD.render(_normalize_emphasis(text or ""))
    return optimize_html(raw, theme=theme, custom=custom)


def optimize_html(content: str, theme: str | dict = "simple", custom: dict | None = None) -> str:
    """一键排版优化：清除冗余样式、统一字号色值、段落间距、图片居中、两端对齐。"""
    t = get_theme(theme, custom=custom)
    s = content or ""

    # 清除 Word / 网页粘贴携带的冗余标签与样式
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<(script|style|iframe|object|link|meta)[^>]*>.*?</\1>", "", s, flags=re.S | re.I)
    s = re.sub(r"\s(class|id|data-[a-z-]+|width|height|align|border|bgcolor|valign)\s*=\s*(['\"]).*?\2", "", s, flags=re.I)
    s = re.sub(r"<font[^>]*>(.*?)</font>", r"\1", s, flags=re.S | re.I)
    s = re.sub(r"<span[^>]*>\s*</span>", "", s, flags=re.I)
    s = re.sub(r"<(div|p)[^>]*>\s*&nbsp;\s*</\1>", "", s, flags=re.I)
    s = re.sub(r"<br\s*/?>\s*<br\s*/?>", "</p><p>", s, flags=re.I)
    s = s.replace("&nbsp;", " ")

    # 用统一 style 覆盖原有 style，保留 src/href/alt 等必要属性
    def _set_style(tag: str, style: str, extra: str = "") -> None:
        nonlocal s
        def _sub(m: re.Match) -> str:
            attrs = m.group(1) or ""
            attrs = re.sub(r"\sstyle\s*=\s*(['\"]).*?\1", "", attrs, flags=re.I | re.S)
            return f"<{tag}{attrs}{extra}{_attrs(style)}>{m.group(2)}</{tag}>"
        s = re.sub(rf"<{tag}([^>]*)>(.*?)</{tag}>", _sub, s, flags=re.S | re.I)

    _set_style("p", t["p"] + t["body"])
    _set_style("h1", t["h2"])
    _set_style("h2", t["h2"])
    _set_style("h3", t["h3"])
    _set_style("h4", t["h3"])
    _set_style("blockquote", t["quote"])
    # 引用块内的段落去掉额外边距并沿用引用配色
    s = re.sub(
        r"(<blockquote[^>]*>)(.*?)(</blockquote>)",
        lambda m: m.group(1) + re.sub(
            r"<p[^>]*>", f"<p{_attrs('margin:0;font-size:15px;line-height:1.75;color:inherit;text-align:justify;')}>", m.group(2), flags=re.I
        ) + m.group(3),
        s, flags=re.S | re.I,
    )
    _set_style("hr", t["hr"])
    _set_style("pre", t["pre"])
    # 自闭合标签 img / hr / br
    def _img_sub(m: re.Match) -> str:
        attrs = re.sub(r"\sstyle\s*=\s*(['\"]).*?\1", "", m.group(1) or "", flags=re.I | re.S)
        if "src=" not in attrs:
            return ""
        return f"<img{attrs}{_attrs(t['img'])}>"
    s = re.sub(r"<img([^>]*?)/?>", _img_sub, s, flags=re.I)
    s = re.sub(r"<hr([^>]*?)/?>", f"<hr{_attrs(t['hr'])}>", s, flags=re.I)

    def _inline_sub(tag: str, style: str) -> None:
        nonlocal s
        s = re.sub(rf"<{tag}([^>]*)>", f"<{tag}{_attrs(style)}>", s, flags=re.I)
    _inline_sub("code", t["code"])

    # 外层统一容器（已有容器则替换其 style）
    if s.startswith("<section"):
        s = re.sub(r"^<section[^>]*>", f"<section{_attrs(t['body'])}>", s, count=1, flags=re.I)
    else:
        s = f"<section{_attrs(t['body'])}>{s}</section>"
    return s.strip()


def styled_inline(content: str, theme: str = "simple") -> str:
    """返回可直接粘贴到富文本编辑器的内联样式 HTML（同 optimize_html）。"""
    return optimize_html(content, theme=theme)


def plain_text(html_content: str) -> str:
    text = re.sub(r"<[^>]+>", "\n", html_content or "")
    return html.unescape(text).strip()


def smart_digest(content: str, limit: int = 120) -> str:
    text = re.sub(r"\s+", " ", plain_text(content))
    return text[:limit]


def diff_paragraphs(old_html: str, new_html: str) -> list[dict]:
    """按段落对比两个版本的正文，返回差异列表。"""
    def _paras(h: str) -> list[str]:
        body = re.split(r"</(p|h[1-6]|blockquote|li|div)>", h or "", flags=re.I)
        return [re.sub(r"\s+", " ", plain_text(part)).strip() for part in body[::2]]
    import difflib
    old_p, new_p = _paras(old_html), _paras(new_html)
    result = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old_p, new_p).get_opcodes():
        if tag == "equal":
            continue
        if tag in ("replace", "delete"):
            result += [{"type": "removed", "text": t} for t in old_p[i1:i2] if t]
        if tag in ("replace", "insert"):
            result += [{"type": "added", "text": t} for t in new_p[j1:j2] if t]
    return result
