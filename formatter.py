"""公众号排版主题库、Markdown 转换与一键排版优化。

输出均为带内联样式的 HTML，保证「一键复制排版」粘贴到公众号后台时零失真。
"""
from __future__ import annotations

import html
import re

from markdown_it import MarkdownIt

# 默认样式覆盖微信公众号编辑器支持的常用排版要素：
# 标题 H1-H6、段落、加粗/斜体/删除线/高亮/上下标/下划线/小字/键盘键、链接、
# 引用与引用内文字及链接、列表与嵌套列表、图片/图注/figure、分割线、行内代码/代码块、
# 表格（标题/行/表头/单元格）、定义列表、内层 section 卡片、视频容器。
_BASE_STYLES: dict[str, str] = {
    "body": "font-size:15px;line-height:1.75;color:#3f3f3f;text-align:justify;letter-spacing:.5px;",
    "p": "margin:0 0 1.5em;",
    "h1": "font-size:22px;font-weight:bold;color:#191919;line-height:1.4;margin:1.6em 0 .8em;",
    "h2": "font-size:18px;font-weight:bold;color:#191919;line-height:1.5;margin:1.8em 0 .8em;padding-left:10px;border-left:3px solid #333;",
    "h3": "font-size:16px;font-weight:bold;color:#333;line-height:1.5;margin:1.5em 0 .6em;",
    "h4": "font-size:15px;font-weight:bold;color:#333;line-height:1.6;margin:1.3em 0 .5em;",
    "h5": "font-size:14px;font-weight:bold;color:#333;line-height:1.6;margin:1.2em 0 .4em;",
    "h6": "font-size:14px;font-weight:bold;color:#666;line-height:1.6;margin:1em 0 .4em;",
    "strong": "font-weight:bold;color:#191919;",
    "em": "font-style:italic;color:inherit;",
    "strike": "text-decoration:line-through;color:#999;",
    "mark": "background:#fff3b0;color:inherit;padding:1px 3px;border-radius:2px;",
    "sup": "font-size:12px;vertical-align:super;line-height:0;",
    "sub": "font-size:12px;vertical-align:sub;line-height:0;",
    "u": "text-decoration:underline;color:inherit;",
    "small": "font-size:12px;color:#888;",
    "kbd": "background:#f5f5f5;border:1px solid #d9d9d9;padding:1px 5px;border-radius:3px;font-size:12px;color:#333;",
    "a": "color:#333333;text-decoration:underline;",
    "quote": "margin:1.2em 0;padding:10px 14px;border-left:4px solid #999;background:#fafafa;color:#666;",
    "quote_p": "margin:0;font-size:14px;line-height:1.75;color:inherit;text-align:justify;",
    "quote_a": "color:inherit;text-decoration:underline;",
    "ul": "margin:0 0 1.5em;padding-left:1.8em;list-style:disc;",
    "ol": "margin:0 0 1.5em;padding-left:1.8em;list-style:decimal;",
    "li": "margin:0 0 .5em;line-height:1.75;",
    "li_ul": "margin:.4em 0 .5em;padding-left:1.6em;list-style:circle;",
    "li_ol": "margin:.4em 0 .5em;padding-left:1.6em;list-style:lower-alpha;",
    "img": "max-width:100%;display:block;margin:12px auto;border-radius:4px;",
    "figcaption": "font-size:12px;color:#999;text-align:center;line-height:1.6;margin:-4px 0 1.4em;",
    "figure": "margin:1.2em 0;padding:0;",
    "hr": "border:none;border-top:1px solid #e8e8e8;margin:1.8em 0;",
    "code": "background:#f5f5f5;padding:2px 5px;border-radius:3px;font-size:14px;",
    "pre": "background:#f7f7f7;padding:12px;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.6;",
    "pre_code": "background:transparent;color:inherit;padding:0;font-size:13px;line-height:1.6;",
    "table": "width:100%;border-collapse:collapse;margin:1.2em 0;font-size:14px;",
    "caption": "font-size:13px;color:#888;text-align:center;padding:0 0 6px;",
    "tr": "border:1px solid #d9d9d9;",
    "th": "border:1px solid #d9d9d9;padding:6px 8px;background:#f7f7f7;text-align:left;",
    "td": "border:1px solid #d9d9d9;padding:6px 8px;",
    "dl": "margin:0 0 1.5em;padding:0;",
    "dt": "font-weight:bold;color:#191919;margin:1em 0 .3em;",
    "dd": "margin:0 0 .6em 1.5em;line-height:1.75;",
    "section": "margin:1.2em 0;padding:12px 14px;border-radius:4px;background:#fafafa;",
    "video": "max-width:100%;display:block;margin:14px auto;",
}

STYLE_KEYS = tuple(_BASE_STYLES.keys()) + ("accent",)
"""可自定义样式项：全部为 CSS 内联声明，对应微信公众号支持的 HTML 排版要素；
accent 为主题强调色（界面标识与默认链接色）。"""


def _make_theme(name: str, desc: str, accent: str, **overrides: str) -> dict:
    data: dict = {"name": name, "desc": desc, "accent": accent}
    data.update(_BASE_STYLES)
    data["accent"] = accent
    if "a" not in overrides:
        data["a"] = f"color:{accent};text-decoration:underline;"
    data.update(overrides)
    return data


THEMES: dict[str, dict] = {
    "simple": _make_theme(
        "简约", "干净留白，适合随笔与日常记录", "#333333",
    ),
    "tech": _make_theme(
        "科技", "清爽蓝调，适合产品、技术与干货", "#1677ff",
        body="font-size:15px;line-height:1.8;color:#333b45;text-align:justify;letter-spacing:.3px;",
        p="margin:0 0 1.4em;",
        h1="font-size:21px;font-weight:bold;color:#1677ff;line-height:1.5;margin:1.7em 0 .8em;",
        h2="font-size:18px;font-weight:bold;color:#1677ff;line-height:1.5;margin:1.8em 0 .8em;padding-bottom:6px;border-bottom:2px solid #1677ff;",
        h3="font-size:16px;font-weight:bold;color:#1f2937;line-height:1.5;margin:1.5em 0 .6em;",
        h4="font-size:15px;font-weight:bold;color:#1677ff;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#0958d9;",
        em="font-style:italic;color:#0958d9;",
        quote="margin:1.2em 0;padding:12px 14px;border-left:4px solid #1677ff;background:#f0f7ff;color:#4b5563;",
        quote_p="margin:0;font-size:14px;line-height:1.75;color:inherit;text-align:justify;",
        ul="margin:0 0 1.4em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.4em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .45em;line-height:1.75;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:6px;",
        figcaption="font-size:12px;color:#8a96a3;text-align:center;line-height:1.6;margin:-6px 0 1.4em;",
        hr="border:none;border-top:1px dashed #91caff;margin:1.8em 0;",
        code="background:#eef4ff;color:#0958d9;padding:2px 5px;border-radius:3px;font-size:14px;",
        pre="background:#f5f8ff;padding:12px;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.6;",
        pre_code="background:transparent;color:#1f2937;padding:0;font-size:13px;line-height:1.6;",
        table="width:100%;border-collapse:collapse;margin:1.2em 0;font-size:13px;",
        th="border:1px solid #d6e4ff;padding:6px 8px;background:#eef4ff;color:#0958d9;text-align:left;",
        td="border:1px solid #d6e4ff;padding:6px 8px;color:#333b45;",
    ),
    "literary": _make_theme(
        "文艺", "温润米色，适合散文、书评与生活美学", "#8c6d52",
        body="font-size:15px;line-height:2;color:#4a423c;text-align:justify;letter-spacing:1px;",
        p="margin:0 0 1.6em;",
        h1="font-size:21px;font-weight:bold;color:#8c6d52;line-height:1.6;margin:1.8em 0 .9em;text-align:center;letter-spacing:2px;",
        h2="font-size:18px;font-weight:bold;color:#8c6d52;line-height:1.6;margin:2em 0 .9em;text-align:center;letter-spacing:2px;",
        h3="font-size:16px;font-weight:bold;color:#6b5544;line-height:1.6;margin:1.6em 0 .7em;",
        h4="font-size:15px;font-weight:bold;color:#8c6d52;line-height:1.6;margin:1.4em 0 .6em;",
        strong="font-weight:bold;color:#7a5f47;",
        em="font-style:italic;color:#8c6d52;",
        quote="margin:1.4em 0;padding:12px 18px;border-left:2px solid #c9a98c;background:#fbf7f2;color:#7a6a5c;font-style:italic;",
        quote_p="margin:0;font-size:14px;line-height:1.9;color:inherit;text-align:justify;font-style:italic;",
        ul="margin:0 0 1.6em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.6em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .55em;line-height:2;",
        img="max-width:100%;display:block;margin:16px auto;border-radius:2px;",
        figcaption="font-size:12px;color:#9b8b7c;text-align:center;line-height:1.6;margin:-6px 0 1.5em;letter-spacing:1px;",
        hr="border:none;border-top:1px solid #e5d8c8;margin:2em auto;width:60%;",
        code="background:#f5efe8;color:#8c6d52;padding:2px 5px;border-radius:3px;font-size:14px;",
        pre="background:#faf6f0;padding:12px;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.7;",
        pre_code="background:transparent;color:#5c4c3d;padding:0;font-size:13px;line-height:1.7;",
        table="width:100%;border-collapse:collapse;margin:1.4em 0;font-size:13px;",
        th="border:1px solid #e0d0bd;padding:6px 8px;background:#f5efe8;color:#6b5544;text-align:left;",
        td="border:1px solid #e0d0bd;padding:6px 8px;color:#5c4f43;",
    ),
    "finance": _make_theme(
        "财经", "沉稳克制，适合行业分析与观点评论", "#1a3b5c",
        body="font-size:15px;line-height:1.75;color:#2f3640;text-align:justify;letter-spacing:.3px;",
        p="margin:0 0 1.5em;",
        h1="font-size:21px;font-weight:bold;color:#1a3b5c;line-height:1.5;margin:1.7em 0 .8em;",
        h2="font-size:18px;font-weight:bold;color:#1a3b5c;line-height:1.5;margin:1.8em 0 .8em;padding-left:10px;border-left:4px solid #1a3b5c;",
        h3="font-size:16px;font-weight:bold;color:#2c4c6b;line-height:1.5;margin:1.5em 0 .6em;",
        h4="font-size:15px;font-weight:bold;color:#b48a4e;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#1a3b5c;",
        em="font-style:italic;color:#b48a4e;",
        a="color:#1a3b5c;text-decoration:underline;",
        quote="margin:1.2em 0;padding:10px 14px;border-left:4px solid #b48a4e;background:#faf8f3;color:#5c5346;",
        quote_p="margin:0;font-size:14px;line-height:1.75;color:inherit;text-align:justify;",
        ul="margin:0 0 1.5em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.5em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .5em;line-height:1.75;",
        img="max-width:100%;display:block;margin:12px auto;",
        figcaption="font-size:12px;color:#8a8f96;text-align:center;line-height:1.6;margin:-4px 0 1.4em;",
        hr="border:none;border-top:1px solid #d9e0e8;margin:1.8em 0;",
        code="background:#f0f2f5;color:#1a3b5c;padding:2px 5px;border-radius:3px;font-size:14px;",
        pre="background:#f5f7fa;padding:12px;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.6;",
        pre_code="background:transparent;color:#2f3640;padding:0;font-size:13px;line-height:1.6;",
        table="width:100%;border-collapse:collapse;margin:1.2em 0;font-size:13px;",
        th="border:1px solid #1a3b5c;padding:6px 8px;background:#1a3b5c;color:#ffffff;text-align:left;",
        td="border:1px solid #cfd8e3;padding:6px 8px;color:#2f3640;",
    ),
    "business": _make_theme(
        "商务", "深蓝金调，适合周报、方案与项目复盘", "#1d3f72",
        body="font-size:15px;line-height:1.8;color:#2c3440;text-align:justify;letter-spacing:.3px;",
        p="margin:0 0 1.45em;",
        h1="font-size:21px;font-weight:bold;color:#1d3f72;line-height:1.5;margin:1.7em 0 .8em;padding-bottom:6px;border-bottom:2px solid #b8860b;",
        h2="font-size:18px;font-weight:bold;color:#1d3f72;line-height:1.5;margin:1.8em 0 .8em;padding:6px 10px;background:#f3f6fb;border-left:4px solid #1d3f72;",
        h3="font-size:16px;font-weight:bold;color:#244c85;line-height:1.5;margin:1.5em 0 .6em;padding-left:8px;border-left:2px solid #b8860b;",
        h4="font-size:15px;font-weight:bold;color:#1d3f72;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#1d3f72;",
        em="font-style:italic;color:#9a6d08;",
        quote="margin:1.3em 0;padding:11px 15px;border-left:4px solid #b8860b;background:#fbf8f1;color:#5b5142;",
        quote_p="margin:0;font-size:14px;line-height:1.75;color:inherit;text-align:justify;",
        ul="margin:0 0 1.45em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.45em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .5em;line-height:1.75;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:4px;",
        figcaption="font-size:12px;color:#7d8794;text-align:center;line-height:1.6;margin:-5px 0 1.4em;",
        hr="border:none;border-top:1px solid #dbe3ef;margin:1.9em 0;",
        code="background:#edf2f9;color:#1d3f72;padding:2px 5px;border-radius:3px;font-size:14px;",
        pre="background:#f5f7fb;padding:12px;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.65;",
        pre_code="background:transparent;color:#2c3440;padding:0;font-size:13px;line-height:1.65;",
        table="width:100%;border-collapse:collapse;margin:1.3em 0;font-size:13px;",
        th="border:1px solid #1d3f72;padding:7px 8px;background:#1d3f72;color:#ffffff;text-align:left;",
        td="border:1px solid #d5deea;padding:7px 8px;color:#2c3440;",
    ),
    "minimal": _make_theme(
        "极简黑", "黑白留白，适合观点、札记与短评", "#111111",
        body="font-size:15px;line-height:1.85;color:#222222;text-align:justify;letter-spacing:.4px;",
        p="margin:0 0 1.6em;",
        h1="font-size:21px;font-weight:bold;color:#111111;line-height:1.45;margin:1.6em 0 .8em;letter-spacing:.5px;",
        h2="font-size:17px;font-weight:bold;color:#111111;line-height:1.5;margin:1.9em 0 .8em;padding-bottom:6px;border-bottom:1px solid #111111;letter-spacing:.5px;",
        h3="font-size:15px;font-weight:bold;color:#111111;line-height:1.6;margin:1.5em 0 .6em;",
        h4="font-size:14px;font-weight:bold;color:#333333;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#000000;",
        em="font-style:italic;color:#555555;",
        quote="margin:1.4em 0;padding:10px 14px;border-left:2px solid #111111;background:#fafafa;color:#555555;",
        quote_p="margin:0;font-size:14px;line-height:1.8;color:inherit;text-align:justify;",
        ul="margin:0 0 1.6em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.6em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .5em;line-height:1.8;",
        img="max-width:100%;display:block;margin:16px auto;border-radius:0;",
        figcaption="font-size:12px;color:#999999;text-align:center;line-height:1.6;margin:-6px 0 1.5em;",
        hr="border:none;border-top:1px solid #111111;margin:2em 0;",
        code="background:#f3f3f3;color:#111111;padding:2px 5px;border-radius:2px;font-size:14px;",
        pre="background:#f7f7f7;padding:12px;border-radius:2px;overflow-x:auto;font-size:13px;line-height:1.65;",
        pre_code="background:transparent;color:#222222;padding:0;font-size:13px;line-height:1.65;",
        table="width:100%;border-collapse:collapse;margin:1.3em 0;font-size:13px;",
        th="border:1px solid #111111;padding:6px 8px;background:#111111;color:#ffffff;text-align:left;",
        td="border:1px solid #dddddd;padding:6px 8px;color:#222222;",
    ),
    "fresh": _make_theme(
        "清新", "薄荷绿调，适合生活方式、健康与日常分享", "#17a673",
        body="font-size:15px;line-height:1.8;color:#33403a;text-align:justify;letter-spacing:.4px;",
        p="margin:0 0 1.5em;",
        h1="font-size:21px;font-weight:bold;color:#17a673;line-height:1.5;margin:1.7em 0 .8em;",
        h2="font-size:18px;font-weight:bold;color:#17a673;line-height:1.5;margin:1.8em 0 .8em;padding:6px 10px;background:#effaf5;border-left:4px solid #17a673;",
        h3="font-size:16px;font-weight:bold;color:#1f7a56;line-height:1.5;margin:1.5em 0 .6em;",
        h4="font-size:15px;font-weight:bold;color:#2a8f68;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#118257;",
        em="font-style:italic;color:#17a673;",
        quote="margin:1.3em 0;padding:11px 15px;border-left:4px solid #7bd3b0;background:#f2fbf7;color:#4c6659;",
        quote_p="margin:0;font-size:14px;line-height:1.75;color:inherit;text-align:justify;",
        ul="margin:0 0 1.5em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.5em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .5em;line-height:1.75;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:10px;",
        figcaption="font-size:12px;color:#7fa18f;text-align:center;line-height:1.6;margin:-5px 0 1.4em;",
        hr="border:none;border-top:1px dashed #a8dfc7;margin:1.8em 0;",
        code="background:#eaf8f1;color:#118257;padding:2px 5px;border-radius:4px;font-size:14px;",
        pre="background:#f2fbf7;padding:12px;border-radius:6px;overflow-x:auto;font-size:13px;line-height:1.65;",
        pre_code="background:transparent;color:#33403a;padding:0;font-size:13px;line-height:1.65;",
        table="width:100%;border-collapse:collapse;margin:1.3em 0;font-size:13px;",
        th="border:1px solid #b9e5d2;padding:6px 8px;background:#eaf8f1;color:#118257;text-align:left;",
        td="border:1px solid #c9ebdd;padding:6px 8px;color:#33403a;",
    ),
    "warm": _make_theme(
        "暖阳", "暖橙奶油色，适合个人故事、成长与情感内容", "#e86f38",
        body="font-size:15px;line-height:1.85;color:#463b35;text-align:justify;letter-spacing:.4px;",
        p="margin:0 0 1.55em;",
        h1="font-size:21px;font-weight:bold;color:#d95b24;line-height:1.5;margin:1.7em 0 .8em;",
        h2="font-size:18px;font-weight:bold;color:#d95b24;line-height:1.5;margin:1.8em 0 .8em;padding-bottom:6px;border-bottom:2px solid #ffd6c2;",
        h3="font-size:16px;font-weight:bold;color:#b35425;line-height:1.5;margin:1.5em 0 .6em;",
        h4="font-size:15px;font-weight:bold;color:#e07a45;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#c9501d;",
        em="font-style:italic;color:#c46834;",
        quote="margin:1.3em 0;padding:12px 15px;border-left:4px solid #f09a6b;background:#fff7ed;color:#7a5b47;",
        quote_p="margin:0;font-size:14px;line-height:1.8;color:inherit;text-align:justify;",
        ul="margin:0 0 1.55em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.55em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .5em;line-height:1.8;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:8px;",
        figcaption="font-size:12px;color:#a68a78;text-align:center;line-height:1.6;margin:-5px 0 1.45em;",
        hr="border:none;border-top:1px solid #ffe0d1;margin:1.9em 0;",
        code="background:#fff1e6;color:#c4521d;padding:2px 5px;border-radius:4px;font-size:14px;",
        pre="background:#fff8f2;padding:12px;border-radius:6px;overflow-x:auto;font-size:13px;line-height:1.65;",
        pre_code="background:transparent;color:#463b35;padding:0;font-size:13px;line-height:1.65;",
        table="width:100%;border-collapse:collapse;margin:1.3em 0;font-size:13px;",
        th="border:1px solid #ffd6c2;padding:6px 8px;background:#fff1e6;color:#b35425;text-align:left;",
        td="border:1px solid #ffe3d5;padding:6px 8px;color:#463b35;",
    ),
    "guofeng": _make_theme(
        "国风", "朱砂米纸与宋体气质，适合传统文化、读书与节气内容", "#9e2b25",
        body="font-family:Georgia,serif;font-size:15px;line-height:1.95;color:#3d332a;text-align:justify;letter-spacing:1px;",
        p="margin:0 0 1.6em;",
        h1="font-family:Georgia,serif;font-size:22px;font-weight:bold;color:#9e2b25;line-height:1.6;margin:1.8em 0 .9em;text-align:center;letter-spacing:3px;",
        h2="font-family:Georgia,serif;font-size:18px;font-weight:bold;color:#9e2b25;line-height:1.6;margin:1.9em 0 .9em;padding:6px 0;text-align:center;letter-spacing:2px;border-top:1px solid #d8c7b0;border-bottom:1px solid #d8c7b0;",
        h3="font-family:Georgia,serif;font-size:16px;font-weight:bold;color:#7b5b3e;line-height:1.6;margin:1.6em 0 .7em;letter-spacing:1px;",
        h4="font-family:Georgia,serif;font-size:15px;font-weight:bold;color:#9e2b25;line-height:1.6;margin:1.4em 0 .6em;letter-spacing:1px;",
        strong="font-weight:bold;color:#9e2b25;",
        em="font-style:italic;color:#7b5b3e;",
        a="color:#9e2b25;text-decoration:underline;",
        quote="margin:1.4em 0;padding:12px 16px;border-left:3px solid #b08b57;background:#f7f1e6;color:#6b5a45;",
        quote_p="margin:0;font-size:14px;line-height:1.9;color:inherit;text-align:justify;letter-spacing:1px;",
        ul="margin:0 0 1.6em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.6em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .55em;line-height:1.9;",
        img="max-width:100%;display:block;margin:16px auto;border-radius:2px;",
        figcaption="font-size:12px;color:#9a8871;text-align:center;line-height:1.6;margin:-6px 0 1.5em;letter-spacing:1px;",
        hr="border:none;border-top:1px solid #d8c7b0;margin:2em auto;width:50%;",
        code="background:#f3eadc;color:#8a3a2f;padding:2px 5px;border-radius:2px;font-size:14px;",
        pre="background:#f8f2e7;padding:12px;border-radius:3px;overflow-x:auto;font-size:13px;line-height:1.7;",
        pre_code="background:transparent;color:#4b3d30;padding:0;font-size:13px;line-height:1.7;",
        table="width:100%;border-collapse:collapse;margin:1.4em 0;font-size:13px;",
        th="border:1px solid #d8c7b0;padding:6px 8px;background:#f3eadc;color:#7b5b3e;text-align:left;",
        td="border:1px solid #e3d6c4;padding:6px 8px;color:#3d332a;",
    ),
    "academic": _make_theme(
        "学术", "克制衬线排版，适合知识科普、论文解读与深度长文", "#2f4f6f",
        body="font-family:Georgia,serif;font-size:15px;line-height:1.85;color:#2b2b2b;text-align:justify;letter-spacing:.2px;",
        p="margin:0 0 1.5em;text-indent:2em;",
        h1="font-family:Georgia,serif;font-size:20px;font-weight:bold;color:#1f3550;line-height:1.5;margin:1.7em 0 .8em;text-align:center;",
        h2="font-family:Georgia,serif;font-size:17px;font-weight:bold;color:#1f3550;line-height:1.5;margin:1.8em 0 .8em;padding-bottom:5px;border-bottom:1px solid #c9d4e0;",
        h3="font-family:Georgia,serif;font-size:15px;font-weight:bold;color:#2f4f6f;line-height:1.6;margin:1.5em 0 .6em;",
        h4="font-family:Georgia,serif;font-size:14px;font-weight:bold;color:#43515f;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#1f3550;",
        em="font-style:italic;color:#43515f;",
        a="color:#2f4f6f;text-decoration:underline;",
        quote="margin:1.3em 0;padding:10px 14px;border-left:3px solid #2f4f6f;background:#f7f9fb;color:#43515f;",
        quote_p="margin:0;font-size:14px;line-height:1.8;color:inherit;text-align:justify;text-indent:0;",
        ul="margin:0 0 1.5em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.5em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .45em;line-height:1.8;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:0;",
        figcaption="font-size:12px;color:#777777;text-align:center;line-height:1.6;margin:-5px 0 1.4em;",
        hr="border:none;border-top:1px solid #c9d4e0;margin:1.9em 0;",
        code="background:#f0f3f7;color:#1f3550;padding:2px 5px;border-radius:2px;font-size:14px;",
        pre="background:#f5f7fa;padding:12px;border-radius:3px;overflow-x:auto;font-size:13px;line-height:1.65;",
        pre_code="background:transparent;color:#2b2b2b;padding:0;font-size:13px;line-height:1.65;",
        table="width:100%;border-collapse:collapse;margin:1.3em 0;font-size:13px;",
        th="border:1px solid #c9d4e0;padding:6px 8px;background:#eef2f6;color:#1f3550;text-align:left;",
        td="border:1px solid #d9e1ea;padding:6px 8px;color:#2b2b2b;",
    ),
    "geek": _make_theme(
        "极客", "深色终端风，适合技术教程、代码与效率工具", "#22d3ee",
        body="background:#0f172a;color:#d6deeb;font-size:14px;line-height:1.8;text-align:justify;letter-spacing:.2px;padding:16px 14px;border-radius:8px;",
        p="margin:0 0 1.4em;color:#d6deeb;",
        h1="font-size:21px;font-weight:bold;color:#67e8f9;line-height:1.5;margin:1.6em 0 .8em;",
        h2="font-size:17px;font-weight:bold;color:#67e8f9;line-height:1.5;margin:1.8em 0 .8em;padding-left:10px;border-left:4px solid #22d3ee;",
        h3="font-size:15px;font-weight:bold;color:#a5b4fc;line-height:1.6;margin:1.5em 0 .6em;",
        h4="font-size:14px;font-weight:bold;color:#93c5fd;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#fde68a;",
        em="font-style:italic;color:#7dd3fc;",
        a="color:#67e8f9;text-decoration:underline;",
        quote="margin:1.3em 0;padding:10px 14px;border-left:4px solid #22d3ee;background:#1e293b;color:#b6c2d4;",
        quote_p="margin:0;font-size:13px;line-height:1.75;color:inherit;text-align:justify;",
        ul="margin:0 0 1.4em;padding-left:1.8em;list-style:disc;color:#d6deeb;",
        ol="margin:0 0 1.4em;padding-left:1.8em;list-style:decimal;color:#d6deeb;",
        li="margin:0 0 .45em;line-height:1.75;color:#d6deeb;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:8px;",
        figcaption="font-size:12px;color:#94a3b8;text-align:center;line-height:1.6;margin:-5px 0 1.4em;",
        hr="border:none;border-top:1px solid #334155;margin:1.8em 0;",
        code="background:#1e293b;color:#7dd3fc;padding:2px 5px;border-radius:3px;font-size:13px;",
        pre="background:#020617;color:#d6deeb;padding:12px;border-radius:6px;overflow-x:auto;font-size:12px;line-height:1.65;border:1px solid #334155;",
        pre_code="background:transparent;color:#d6deeb;padding:0;font-size:12px;line-height:1.65;",
        table="width:100%;border-collapse:collapse;margin:1.3em 0;font-size:13px;color:#d6deeb;",
        th="border:1px solid #334155;padding:6px 8px;background:#1e293b;color:#7dd3fc;text-align:left;",
        td="border:1px solid #334155;padding:6px 8px;color:#d6deeb;",
    ),
    "news": _make_theme(
        "资讯", "红色头条风，适合热点快讯、行业观察与媒体稿件", "#d93025",
        body="font-size:15px;line-height:1.78;color:#222222;text-align:justify;letter-spacing:.3px;",
        p="margin:0 0 1.45em;",
        h1="font-size:22px;font-weight:bold;color:#222222;line-height:1.45;margin:1.6em 0 .8em;",
        h2="font-size:18px;font-weight:bold;color:#d93025;line-height:1.5;margin:1.8em 0 .8em;padding-left:10px;border-left:4px solid #d93025;",
        h3="font-size:16px;font-weight:bold;color:#222222;line-height:1.5;margin:1.5em 0 .6em;",
        h4="font-size:15px;font-weight:bold;color:#d93025;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#c62828;",
        em="font-style:italic;color:#d93025;",
        quote="margin:1.25em 0;padding:10px 14px;border-left:4px solid #d93025;background:#fff5f5;color:#5f3a3a;",
        quote_p="margin:0;font-size:14px;line-height:1.75;color:inherit;text-align:justify;",
        ul="margin:0 0 1.45em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.45em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .45em;line-height:1.75;",
        img="max-width:100%;display:block;margin:12px auto;border-radius:4px;",
        figcaption="font-size:12px;color:#888888;text-align:center;line-height:1.6;margin:-4px 0 1.4em;",
        hr="border:none;border-top:1px solid #f0d6d4;margin:1.8em 0;",
        code="background:#fff1f0;color:#c62828;padding:2px 5px;border-radius:3px;font-size:14px;",
        pre="background:#fff7f6;padding:12px;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.65;",
        pre_code="background:transparent;color:#222222;padding:0;font-size:13px;line-height:1.65;",
        table="width:100%;border-collapse:collapse;margin:1.2em 0;font-size:13px;",
        th="border:1px solid #d93025;padding:6px 8px;background:#fff0ef;color:#c62828;text-align:left;",
        td="border:1px solid #f0d6d4;padding:6px 8px;color:#222222;",
    ),
    "editorial": _make_theme(
        "杂志", "精致衬线与细线分隔，适合专栏、人物与深度特稿", "#7b3f00",
        body="font-family:Georgia,serif;font-size:15px;line-height:1.95;color:#2e2a26;text-align:justify;letter-spacing:.5px;",
        p="margin:0 0 1.6em;",
        h1="font-family:Georgia,serif;font-size:22px;font-weight:bold;color:#1a1714;line-height:1.45;margin:1.6em 0 .9em;padding-bottom:10px;border-bottom:3px double #7b3f00;",
        h2="font-family:Georgia,serif;font-size:18px;font-weight:bold;color:#7b3f00;line-height:1.5;margin:1.9em 0 .8em;padding-bottom:5px;border-bottom:1px solid #d9cbb8;",
        h3="font-family:Georgia,serif;font-size:16px;font-weight:bold;color:#3c3228;line-height:1.55;margin:1.5em 0 .6em;",
        h4="font-family:Georgia,serif;font-size:15px;font-weight:bold;color:#7b3f00;line-height:1.6;margin:1.3em 0 .5em;",
        h5="font-family:Georgia,serif;font-size:14px;font-weight:bold;color:#5c4b3a;margin:1.2em 0 .4em;",
        h6="font-family:Georgia,serif;font-size:14px;font-weight:bold;color:#8c7a66;margin:1em 0 .4em;",
        strong="font-weight:bold;color:#1a1714;",
        em="font-style:italic;color:#7b3f00;",
        strike="text-decoration:line-through;color:#a89b8c;",
        mark="background:#f7e8d0;color:#5c3a12;padding:1px 3px;",
        a="color:#7b3f00;text-decoration:underline;",
        quote="margin:1.4em 0;padding:14px 18px;border-top:1px solid #d9cbb8;border-bottom:1px solid #d9cbb8;background:#faf6f0;color:#6b5b4b;font-style:italic;",
        quote_p="margin:0;font-size:14px;line-height:1.9;color:inherit;text-align:justify;font-style:italic;",
        quote_a="color:#7b3f00;text-decoration:underline;",
        ul="margin:0 0 1.5em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.5em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .5em;line-height:1.9;",
        li_ul="margin:.4em 0;border-left:1px solid #d9cbb8;padding-left:1.4em;list-style:circle;",
        li_ol="margin:.4em 0;border-left:1px solid #d9cbb8;padding-left:1.4em;list-style:lower-roman;",
        img="max-width:100%;display:block;margin:16px auto;",
        figcaption="font-size:12px;color:#9b8b7c;text-align:center;line-height:1.6;margin:-6px 0 1.6em;letter-spacing:1px;",
        figure="margin:1.6em 0;",
        hr="border:none;border-top:3px double #d9cbb8;margin:2em auto;width:45%;",
        code="background:#f4ede3;color:#7b3f00;padding:2px 5px;border-radius:2px;font-size:14px;",
        pre="background:#faf6f0;padding:12px;border-radius:3px;overflow-x:auto;font-size:13px;line-height:1.7;",
        pre_code="background:transparent;color:#3c3228;padding:0;font-size:13px;line-height:1.7;",
        table="width:100%;border-collapse:collapse;margin:1.4em 0;font-size:13px;",
        caption="font-size:12px;color:#9b8b7c;text-align:center;padding:0 0 6px;letter-spacing:1px;",
        tr="border-top:1px solid #d9cbb8;border-bottom:1px solid #d9cbb8;",
        th="border:none;padding:8px;background:#f4ede3;color:#7b3f00;text-align:left;",
        td="border:none;border-bottom:1px solid #ece2d4;padding:8px;color:#3c3228;",
        section="margin:1.5em 0;padding:14px 16px;border-top:2px solid #7b3f00;background:#faf6f0;",
    ),
    "card": _make_theme(
        "卡片", "分层卡片与留白，适合教程清单、干货与知识整理", "#4f46e5",
        body="font-size:15px;line-height:1.8;color:#334155;text-align:justify;letter-spacing:.3px;",
        p="margin:0 0 1.4em;",
        h1="font-size:21px;font-weight:bold;color:#1e293b;line-height:1.45;margin:1.5em 0 .8em;padding:12px 14px;background:#eef2ff;border-radius:8px;border-left:5px solid #4f46e5;",
        h2="font-size:18px;font-weight:bold;color:#4f46e5;line-height:1.5;margin:1.7em 0 .8em;padding:8px 12px;background:#f5f6ff;border-radius:6px;",
        h3="font-size:16px;font-weight:bold;color:#312e81;line-height:1.5;margin:1.4em 0 .6em;",
        h4="font-size:15px;font-weight:bold;color:#4f46e5;line-height:1.6;margin:1.2em 0 .5em;",
        h5="font-size:14px;font-weight:bold;color:#64748b;margin:1em 0 .4em;",
        h6="font-size:14px;font-weight:bold;color:#94a3b8;margin:1em 0 .4em;",
        strong="font-weight:bold;color:#4338ca;",
        em="font-style:italic;color:#6366f1;",
        strike="text-decoration:line-through;color:#94a3b8;",
        mark="background:#e0e7ff;color:#3730a3;padding:1px 4px;border-radius:3px;",
        kbd="background:#f1f5f9;border:1px solid #cbd5e1;padding:1px 5px;border-radius:4px;font-size:12px;color:#4f46e5;",
        a="color:#4f46e5;text-decoration:underline;",
        quote="margin:1.3em 0;padding:12px 16px;border-left:4px solid #818cf8;background:#f5f6ff;border-radius:0 8px 8px 0;color:#475569;",
        quote_p="margin:0;font-size:14px;line-height:1.75;color:inherit;text-align:justify;",
        quote_a="color:#4f46e5;text-decoration:underline;",
        ul="margin:0 0 1.4em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.4em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .45em;line-height:1.75;",
        li_ul="margin:.4em 0;padding-left:1.5em;list-style:circle;color:#64748b;",
        li_ol="margin:.4em 0;padding-left:1.5em;list-style:lower-alpha;color:#64748b;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:10px;",
        figcaption="font-size:12px;color:#94a3b8;text-align:center;line-height:1.6;margin:-4px 0 1.4em;",
        figure="margin:1.4em 0;padding:10px;background:#f8fafc;border-radius:10px;",
        hr="border:none;border-top:1px solid #e2e8f0;margin:1.9em 0;",
        code="background:#eef2ff;color:#4338ca;padding:2px 5px;border-radius:4px;font-size:14px;",
        pre="background:#f8fafc;border:1px solid #e2e8f0;padding:12px;border-radius:8px;overflow-x:auto;font-size:13px;line-height:1.65;",
        pre_code="background:transparent;color:#334155;padding:0;font-size:13px;line-height:1.65;",
        table="width:100%;border-collapse:separate;border-spacing:0;margin:1.3em 0;font-size:13px;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;",
        caption="font-size:12px;color:#64748b;text-align:center;padding:0 0 8px;",
        tr="border-bottom:1px solid #e2e8f0;",
        th="border:none;padding:8px;background:#eef2ff;color:#4338ca;text-align:left;",
        td="border:none;border-bottom:1px solid #f1f5f9;padding:8px;color:#334155;",
        dl="margin:0 0 1.4em;",
        dt="font-weight:bold;color:#4338ca;margin:1em 0 .3em;",
        dd="margin:0 0 .6em 1.4em;color:#475569;",
        section="margin:1.3em 0;padding:14px 16px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;",
    ),
    "note": _make_theme(
        "便签", "暖黄纸感与手记氛围，适合读书笔记、灵感与日记", "#b45309",
        body="font-size:15px;line-height:1.95;color:#4b4036;text-align:justify;letter-spacing:.6px;",
        p="margin:0 0 1.5em;",
        h1="font-size:21px;font-weight:bold;color:#92400e;line-height:1.5;margin:1.6em 0 .8em;padding-bottom:6px;border-bottom:2px dashed #f5c97b;",
        h2="font-size:18px;font-weight:bold;color:#b45309;line-height:1.5;margin:1.8em 0 .8em;padding-left:10px;border-left:3px solid #f59e0b;",
        h3="font-size:16px;font-weight:bold;color:#78350f;line-height:1.55;margin:1.5em 0 .6em;",
        h4="font-size:15px;font-weight:bold;color:#b45309;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#92400e;",
        em="font-style:italic;color:#b45309;",
        strike="text-decoration:line-through;color:#b5a38e;",
        mark="background:#fef08a;color:#78350f;padding:1px 4px;border-radius:2px;",
        sup="font-size:12px;vertical-align:super;color:#b45309;",
        a="color:#b45309;text-decoration:underline;",
        quote="margin:1.3em 0;padding:12px 16px;background:#fffbeb;border-left:4px solid #fbbf24;border-radius:0 6px 6px 0;color:#785a3a;font-style:italic;",
        quote_p="margin:0;font-size:14px;line-height:1.9;color:inherit;text-align:justify;font-style:italic;",
        quote_a="color:#b45309;text-decoration:underline;",
        ul="margin:0 0 1.5em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.5em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .5em;line-height:1.9;",
        li_ul="margin:.4em 0;padding-left:1.5em;list-style:circle;color:#8a6d52;",
        li_ol="margin:.4em 0;padding-left:1.5em;list-style:lower-alpha;color:#8a6d52;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:6px;",
        figcaption="font-size:12px;color:#a48a70;text-align:center;line-height:1.6;margin:-5px 0 1.5em;",
        figure="margin:1.4em 0;padding:8px;background:#fffdf7;border:1px dashed #ecd9b5;border-radius:6px;",
        hr="border:none;border-top:1px dashed #e5c88f;margin:1.9em 0;",
        code="background:#fef3c7;color:#92400e;padding:2px 5px;border-radius:3px;font-size:14px;",
        pre="background:#fffbeb;border:1px dashed #f5d899;padding:12px;border-radius:6px;overflow-x:auto;font-size:13px;line-height:1.7;",
        pre_code="background:transparent;color:#5c4a38;padding:0;font-size:13px;line-height:1.7;",
        table="width:100%;border-collapse:collapse;margin:1.3em 0;font-size:13px;",
        caption="font-size:12px;color:#a48a70;text-align:center;padding:0 0 6px;",
        tr="border:1px solid #edd9b8;",
        th="border:1px solid #edd9b8;padding:6px 8px;background:#fef3c7;color:#92400e;text-align:left;",
        td="border:1px solid #f3e5cd;padding:6px 8px;color:#4b4036;",
        section="margin:1.3em 0;padding:14px 16px;background:#fffbeb;border:1px dashed #f0cf91;border-radius:8px;",
    ),
    "product": _make_theme(
        "产品", "现代靛紫与利落层级，适合产品发布、更新日志与功能介绍", "#6d28d9",
        body="font-size:15px;line-height:1.8;color:#312e45;text-align:justify;letter-spacing:.2px;",
        p="margin:0 0 1.4em;",
        h1="font-size:22px;font-weight:bold;color:#1e1b4b;line-height:1.4;margin:1.5em 0 .8em;padding:10px 14px;background:#ede9fe;border-radius:6px;border-left:5px solid #6d28d9;",
        h2="font-size:18px;font-weight:bold;color:#6d28d9;line-height:1.5;margin:1.7em 0 .7em;padding-bottom:5px;border-bottom:2px solid #ddd6fe;",
        h3="font-size:16px;font-weight:bold;color:#4c1d95;line-height:1.5;margin:1.4em 0 .6em;",
        h4="font-size:15px;font-weight:bold;color:#7c3aed;line-height:1.6;margin:1.2em 0 .5em;",
        strong="font-weight:bold;color:#5b21b6;",
        em="font-style:italic;color:#7c3aed;",
        strike="text-decoration:line-through;color:#a1a1aa;",
        mark="background:#ddd6fe;color:#4c1d95;padding:1px 4px;border-radius:3px;",
        kbd="background:#f3f0ff;border:1px solid #ddd6fe;padding:1px 5px;border-radius:4px;font-size:12px;color:#6d28d9;",
        a="color:#6d28d9;text-decoration:none;border-bottom:1px solid #c4b5fd;",
        quote="margin:1.3em 0;padding:12px 16px;border-left:4px solid #8b5cf6;background:#f5f3ff;border-radius:0 6px 6px 0;color:#5b5480;",
        quote_p="margin:0;font-size:14px;line-height:1.75;color:inherit;text-align:justify;",
        quote_a="color:#6d28d9;text-decoration:underline;",
        ul="margin:0 0 1.4em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.4em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .45em;line-height:1.75;",
        li_ul="margin:.4em 0;padding-left:1.5em;list-style:circle;color:#6d28d9;",
        li_ol="margin:.4em 0;padding-left:1.5em;list-style:lower-alpha;color:#6d28d9;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:8px;",
        figcaption="font-size:12px;color:#8b85a8;text-align:center;line-height:1.6;margin:-5px 0 1.4em;",
        figure="margin:1.4em 0;padding:8px;background:#faf9ff;border:1px solid #ede9fe;border-radius:8px;",
        hr="border:none;border-top:1px solid #ddd6fe;margin:1.9em 0;",
        code="background:#f3f0ff;color:#6d28d9;padding:2px 5px;border-radius:4px;font-size:14px;",
        pre="background:#1e1b4b;padding:12px;border-radius:8px;overflow-x:auto;font-size:13px;line-height:1.65;",
        pre_code="background:transparent;color:#e9e5ff;padding:0;font-size:13px;line-height:1.65;",
        table="width:100%;border-collapse:collapse;margin:1.3em 0;font-size:13px;",
        caption="font-size:12px;color:#8b85a8;text-align:center;padding:0 0 6px;",
        tr="border-bottom:1px solid #ede9fe;",
        th="border:none;padding:8px;background:#ede9fe;color:#5b21b6;text-align:left;",
        td="border:none;border-bottom:1px solid #f1efff;padding:8px;color:#312e45;",
        dl="margin:0 0 1.4em;",
        dt="font-weight:bold;color:#5b21b6;margin:1em 0 .3em;",
        dd="margin:0 0 .6em 1.4em;color:#5b5480;",
        section="margin:1.3em 0;padding:14px 16px;background:#f5f3ff;border:1px solid #ddd6fe;border-radius:8px;",
    ),
    "health": _make_theme(
        "健康", "清透青蓝与舒缓留白，适合健康科普、医疗与养生内容", "#0e7490",
        body="font-size:15px;line-height:1.9;color:#2b454e;text-align:justify;letter-spacing:.4px;",
        p="margin:0 0 1.5em;",
        h1="font-size:21px;font-weight:bold;color:#0e7490;line-height:1.45;margin:1.6em 0 .8em;padding-bottom:8px;border-bottom:2px solid #99f6e4;",
        h2="font-size:18px;font-weight:bold;color:#0e7490;line-height:1.5;margin:1.8em 0 .8em;padding:6px 12px;background:#ecfeff;border-radius:6px;border-left:4px solid #14b8a6;",
        h3="font-size:16px;font-weight:bold;color:#155e75;line-height:1.5;margin:1.5em 0 .6em;",
        h4="font-size:15px;font-weight:bold;color:#0d9488;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#0e7490;",
        em="font-style:italic;color:#0d9488;",
        strike="text-decoration:line-through;color:#94a3b8;",
        mark="background:#ccfbf1;color:#115e59;padding:1px 4px;border-radius:3px;",
        sup="font-size:11px;vertical-align:super;color:#0e7490;",
        sub="font-size:11px;vertical-align:sub;color:#0e7490;",
        a="color:#0e7490;text-decoration:underline;",
        quote="margin:1.3em 0;padding:12px 16px;border-left:4px solid #2dd4bf;background:#f0fdfa;border-radius:0 8px 8px 0;color:#47666d;",
        quote_p="margin:0;font-size:14px;line-height:1.85;color:inherit;text-align:justify;",
        quote_a="color:#0e7490;text-decoration:underline;",
        ul="margin:0 0 1.5em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.5em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .5em;line-height:1.85;",
        li_ul="margin:.4em 0;padding-left:1.5em;list-style:circle;color:#0d9488;",
        li_ol="margin:.4em 0;padding-left:1.5em;list-style:lower-alpha;color:#0d9488;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:10px;",
        figcaption="font-size:12px;color:#78939b;text-align:center;line-height:1.6;margin:-5px 0 1.4em;",
        figure="margin:1.4em 0;padding:10px;background:#f0fdfa;border-radius:10px;",
        hr="border:none;border-top:1px dashed #99f6e4;margin:1.9em 0;",
        code="background:#ecfeff;color:#0e7490;padding:2px 5px;border-radius:4px;font-size:14px;",
        pre="background:#f0fdfa;padding:12px;border-radius:6px;overflow-x:auto;font-size:13px;line-height:1.7;",
        pre_code="background:transparent;color:#2b454e;padding:0;font-size:13px;line-height:1.7;",
        table="width:100%;border-collapse:collapse;margin:1.3em 0;font-size:13px;",
        caption="font-size:12px;color:#78939b;text-align:center;padding:0 0 6px;",
        tr="border-bottom:1px solid #cffafe;",
        th="border:1px solid #99f6e4;padding:7px 8px;background:#ccfbf1;color:#115e59;text-align:left;",
        td="border:1px solid #cffafe;padding:7px 8px;color:#2b454e;",
        dl="margin:0 0 1.5em;",
        dt="font-weight:bold;color:#0e7490;margin:1em 0 .3em;",
        dd="margin:0 0 .6em 1.5em;color:#47666d;",
        section="margin:1.3em 0;padding:14px 16px;background:#f0fdfa;border:1px solid #cffafe;border-radius:10px;",
    ),
    "podcast": _make_theme(
        "播客", "深紫声场与音频适配，适合播客文字稿、访谈与音频节目", "#a855f7",
        body="background:#1e1b2e;color:#e2dcf0;font-size:15px;line-height:1.85;text-align:justify;letter-spacing:.3px;padding:16px 14px;border-radius:8px;",
        p="margin:0 0 1.5em;color:#e2dcf0;",
        h1="font-size:21px;font-weight:bold;color:#e9d5ff;line-height:1.45;margin:1.6em 0 .8em;padding-left:12px;border-left:4px solid #a855f7;",
        h2="font-size:18px;font-weight:bold;color:#c084fc;line-height:1.5;margin:1.8em 0 .8em;padding-bottom:6px;border-bottom:1px solid #4c3d6e;",
        h3="font-size:16px;font-weight:bold;color:#d8b4fe;line-height:1.5;margin:1.5em 0 .6em;",
        h4="font-size:15px;font-weight:bold;color:#a78bfa;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#fde68a;",
        em="font-style:italic;color:#d8b4fe;",
        strike="text-decoration:line-through;color:#8b82a3;",
        mark="background:#581c87;color:#f5d0fe;padding:1px 4px;border-radius:3px;",
        a="color:#c084fc;text-decoration:underline;",
        quote="margin:1.3em 0;padding:12px 16px;border-left:4px solid #a855f7;background:#2b2540;color:#cfc8e2;border-radius:0 6px 6px 0;",
        quote_p="margin:0;font-size:14px;line-height:1.8;color:inherit;text-align:justify;",
        quote_a="color:#e9d5ff;text-decoration:underline;",
        ul="margin:0 0 1.5em;padding-left:1.8em;list-style:disc;color:#e2dcf0;",
        ol="margin:0 0 1.5em;padding-left:1.8em;list-style:decimal;color:#e2dcf0;",
        li="margin:0 0 .5em;line-height:1.8;color:#e2dcf0;",
        li_ul="margin:.4em 0;padding-left:1.5em;list-style:circle;color:#c4b5fd;",
        li_ol="margin:.4em 0;padding-left:1.5em;list-style:lower-alpha;color:#c4b5fd;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:8px;",
        figcaption="font-size:12px;color:#a79ec0;text-align:center;line-height:1.6;margin:-5px 0 1.4em;",
        figure="margin:1.4em 0;padding:10px;background:#26223a;border-radius:8px;",
        hr="border:none;border-top:1px solid #4c3d6e;margin:1.9em 0;",
        code="background:#2b2540;color:#d8b4fe;padding:2px 5px;border-radius:3px;font-size:14px;",
        pre="background:#151224;padding:12px;border-radius:6px;overflow-x:auto;font-size:13px;line-height:1.65;border:1px solid #4c3d6e;",
        pre_code="background:transparent;color:#e2dcf0;padding:0;font-size:13px;line-height:1.65;",
        table="width:100%;border-collapse:collapse;margin:1.3em 0;font-size:13px;color:#e2dcf0;",
        caption="font-size:12px;color:#a79ec0;text-align:center;padding:0 0 6px;",
        tr="border-bottom:1px solid #4c3d6e;",
        th="border:1px solid #4c3d6e;padding:7px 8px;background:#2b2540;color:#d8b4fe;text-align:left;",
        td="border:1px solid #4c3d6e;padding:7px 8px;color:#e2dcf0;",
        section="margin:1.3em 0;padding:14px 16px;background:#2b2540;border:1px solid #4c3d6e;border-radius:8px;",
        video="max-width:100%;display:block;margin:14px auto;border-radius:8px;",
    ),
    "legal": _make_theme(
        "法务", "严谨黑白条款风，适合声明、合规告知与合同解读", "#1f2937",
        body="font-family:Georgia,serif;font-size:15px;line-height:1.85;color:#1f2937;text-align:justify;letter-spacing:.2px;",
        p="margin:0 0 1.4em;text-indent:2em;",
        h1="font-size:20px;font-weight:bold;color:#111827;line-height:1.5;margin:1.6em 0 .8em;text-align:center;letter-spacing:2px;",
        h2="font-size:17px;font-weight:bold;color:#111827;line-height:1.5;margin:1.7em 0 .7em;padding-bottom:5px;border-bottom:2px solid #111827;",
        h3="font-size:15px;font-weight:bold;color:#374151;line-height:1.6;margin:1.4em 0 .5em;",
        h4="font-size:15px;font-weight:bold;color:#4b5563;line-height:1.6;margin:1.2em 0 .4em;",
        h5="font-size:14px;font-weight:bold;color:#4b5563;margin:1em 0 .4em;",
        h6="font-size:14px;font-weight:bold;color:#6b7280;margin:1em 0 .4em;",
        strong="font-weight:bold;color:#111827;",
        em="font-style:italic;color:#374151;",
        strike="text-decoration:line-through;color:#9ca3af;",
        sup="font-size:11px;vertical-align:super;",
        sub="font-size:11px;vertical-align:sub;",
        small="font-size:12px;color:#6b7280;",
        a="color:#1f2937;text-decoration:underline;",
        quote="margin:1.3em 0;padding:12px 16px;border:1px solid #d1d5db;background:#f9fafb;color:#4b5563;",
        quote_p="margin:0;font-size:14px;line-height:1.8;color:inherit;text-align:justify;text-indent:0;",
        quote_a="color:#111827;text-decoration:underline;",
        ul="margin:0 0 1.4em;padding-left:2em;list-style:decimal;",
        ol="margin:0 0 1.4em;padding-left:2em;list-style:lower-alpha;",
        li="margin:0 0 .45em;line-height:1.8;",
        li_ul="margin:.4em 0;padding-left:1.6em;list-style:lower-roman;",
        li_ol="margin:.4em 0;padding-left:1.6em;list-style:decimal;",
        img="max-width:100%;display:block;margin:12px auto;",
        figcaption="font-size:12px;color:#6b7280;text-align:center;line-height:1.6;margin:-4px 0 1.4em;",
        figure="margin:1.4em 0;padding:8px;border:1px solid #e5e7eb;",
        hr="border:none;border-top:1px solid #111827;margin:1.9em 0;",
        code="background:#f3f4f6;color:#111827;padding:2px 5px;border-radius:2px;font-size:14px;",
        pre="background:#f9fafb;border:1px solid #d1d5db;padding:12px;border-radius:2px;overflow-x:auto;font-size:13px;line-height:1.65;",
        pre_code="background:transparent;color:#1f2937;padding:0;font-size:13px;line-height:1.65;",
        table="width:100%;border-collapse:collapse;margin:1.3em 0;font-size:13px;",
        caption="font-size:12px;color:#4b5563;text-align:center;padding:0 0 6px;letter-spacing:1px;",
        tr="border:1px solid #9ca3af;",
        th="border:1px solid #111827;padding:7px 8px;background:#e5e7eb;color:#111827;text-align:left;",
        td="border:1px solid #9ca3af;padding:7px 8px;color:#1f2937;",
        dl="margin:0 0 1.4em;",
        dt="font-weight:bold;color:#111827;margin:1em 0 .3em;",
        dd="margin:0 0 .5em 1.5em;text-indent:0;",
        section="margin:1.3em 0;padding:14px 16px;border:1px solid #9ca3af;background:#f9fafb;",
    ),
    "kids": _make_theme(
        "亲子", "明快圆润与彩色强调，适合亲子共读、育儿与儿童科普", "#e11d48",
        body="font-size:16px;line-height:1.95;color:#3f3748;text-align:justify;letter-spacing:.5px;",
        p="margin:0 0 1.5em;",
        h1="font-size:22px;font-weight:bold;color:#e11d48;line-height:1.45;margin:1.5em 0 .8em;padding:10px 14px;background:#fff1f2;border-radius:12px;border-bottom:4px solid #fb7185;",
        h2="font-size:18px;font-weight:bold;color:#f59e0b;line-height:1.5;margin:1.8em 0 .8em;padding:6px 12px;background:#fffbeb;border-radius:10px;border-left:5px solid #fbbf24;",
        h3="font-size:16px;font-weight:bold;color:#e11d48;line-height:1.55;margin:1.5em 0 .6em;",
        h4="font-size:15px;font-weight:bold;color:#0284c7;line-height:1.6;margin:1.3em 0 .5em;",
        strong="font-weight:bold;color:#e11d48;",
        em="font-style:italic;color:#f59e0b;",
        strike="text-decoration:line-through;color:#c4b5c9;",
        mark="background:#fef08a;color:#92400e;padding:2px 5px;border-radius:4px;",
        sup="font-size:12px;vertical-align:super;color:#e11d48;",
        a="color:#e11d48;text-decoration:underline;",
        quote="margin:1.3em 0;padding:12px 16px;border-left:5px solid #fb7185;background:#fff1f2;border-radius:0 12px 12px 0;color:#6b4a58;",
        quote_p="margin:0;font-size:15px;line-height:1.9;color:inherit;text-align:justify;",
        quote_a="color:#e11d48;text-decoration:underline;",
        ul="margin:0 0 1.5em;padding-left:1.8em;list-style:disc;",
        ol="margin:0 0 1.5em;padding-left:1.8em;list-style:decimal;",
        li="margin:0 0 .55em;line-height:1.9;",
        li_ul="margin:.4em 0;padding-left:1.5em;list-style:circle;color:#f59e0b;",
        li_ol="margin:.4em 0;padding-left:1.5em;list-style:lower-alpha;color:#0284c7;",
        img="max-width:100%;display:block;margin:14px auto;border-radius:14px;",
        figcaption="font-size:12px;color:#9b8aa3;text-align:center;line-height:1.6;margin:-5px 0 1.5em;",
        figure="margin:1.5em 0;padding:10px;background:#fff7f8;border-radius:14px;",
        hr="border:none;border-top:2px dashed #fda4af;margin:1.9em 0;",
        code="background:#fff1f2;color:#be123c;padding:2px 6px;border-radius:5px;font-size:14px;",
        pre="background:#fff7f8;border:2px dashed #fecdd3;padding:12px;border-radius:12px;overflow-x:auto;font-size:13px;line-height:1.7;",
        pre_code="background:transparent;color:#3f3748;padding:0;font-size:13px;line-height:1.7;",
        table="width:100%;border-collapse:collapse;margin:1.4em 0;font-size:14px;",
        caption="font-size:13px;color:#e11d48;text-align:center;padding:0 0 6px;font-weight:bold;",
        tr="border-bottom:1px solid #fecdd3;",
        th="border:1px solid #fda4af;padding:7px 8px;background:#fff1f2;color:#be123c;text-align:left;",
        td="border:1px solid #fecdd3;padding:7px 8px;color:#3f3748;",
        dl="margin:0 0 1.5em;",
        dt="font-weight:bold;color:#e11d48;margin:1em 0 .3em;",
        dd="margin:0 0 .6em 1.5em;",
        section="margin:1.4em 0;padding:14px 16px;background:#fff7f8;border:2px dashed #fda4af;border-radius:14px;",
    ),
}

_MD = MarkdownIt("commonmark", {"html": True, "linkify": True, "breaks": True}).enable(["table", "strikethrough"])


def _wx_inline_tag(marker: str, tag: str, reject_double: bool = False):
    """扩展 Markdown 行内语法：==高亮==、^上标^、~下标~，输出可被模板样式控制的标签。"""
    def _rule(state, silent: bool) -> bool:
        pos = state.pos
        if state.src[pos:pos + len(marker)] != marker:
            return False
        if reject_double and state.src[pos:pos + 2] == marker * 2:
            return False
        end = state.src.find(marker, pos + len(marker))
        if end <= pos + len(marker):
            return False
        inner = state.src[pos + len(marker):end]
        if not inner.strip() or "\n" in inner:
            return False
        # 上/下标只匹配短且无空格的内容，避免误伤「10~20 元」这类普通文本
        if marker in ("^", "~") and (len(inner) > 12 or any(ch.isspace() for ch in inner)):
            return False
        if not silent:
            token = state.push("html_inline", "", 0)
            token.content = f"<{tag}>{html.escape(inner)}</{tag}>"
            state.pos = end + len(marker)
        return True
    return _rule


_MD.inline.ruler.before("strikethrough", "wx_mark", _wx_inline_tag("==", "mark"))
_MD.inline.ruler.before("strikethrough", "wx_sup", _wx_inline_tag("^", "sup"))
_MD.inline.ruler.before("strikethrough", "wx_sub", _wx_inline_tag("~", "sub", reject_double=True))


def theme_list() -> list[dict]:
    return [{"key": k, "name": v["name"], "desc": v["desc"], "accent": v["accent"], "builtin": True}
            for k, v in THEMES.items()]


def get_theme(theme: str | dict | None = None, custom: dict | None = None) -> dict:
    """解析主题：优先自定义字典/自定义模板 styles，其次内置主题，缺失项用简约主题补全。"""
    base = dict(_BASE_STYLES)
    base["accent"] = "#333333"
    explicit: set[str] = set()
    if isinstance(theme, dict):
        explicit = {k for k, v in theme.items() if k in STYLE_KEYS and v}
        base.update({k: v for k, v in theme.items() if k in STYLE_KEYS and v})
    elif isinstance(theme, str) and theme in THEMES:
        base.update(THEMES[theme])
        return base
    elif custom:
        explicit = {k for k, v in custom.items() if k in STYLE_KEYS and v}
        base.update({k: v for k, v in custom.items() if k in STYLE_KEYS and v})
    # 兼容旧版自定义模板：旧版本没有独立的 h1/h4/a/quote_p 样式键，保持升级前表现
    if "h1" not in explicit:
        base["h1"] = base["h2"]
    if "h4" not in explicit:
        base["h4"] = base["h3"]
    if "a" not in explicit:
        base["a"] = f"color:{base['accent']};text-decoration:underline;"
    # 旧版模板未定义 h5/h6 时跟随 h4，避免与新版默认样式不一致
    if "h5" not in explicit:
        base["h5"] = base["h4"]
    if "h6" not in explicit:
        base["h6"] = base["h4"]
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


def sanitize_html(html_content: str) -> str:
    """移除公众号不安全/不支持的标签与属性，限制脚本注入。"""
    s = html_content or ""
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<(script|style|iframe|object|embed|link|meta|form|input|button|select|textarea)\b[^>]*>.*?</\1>", "", s, flags=re.S | re.I)
    s = re.sub(r"<(script|style|iframe|object|embed|link|meta|form|input|button|select|textarea)\b[^>]*/?>", "", s, flags=re.I)
    s = re.sub(r"\son[a-z]+\s*=\s*(['\"]).*?\1", "", s, flags=re.I | re.S)
    s = re.sub(r"\son[a-z]+\s*=\s*[^\s>]+", "", s, flags=re.I)
    s = re.sub(r"(href|src)\s*=\s*(['\"])\s*javascript:[^'\"]*\2", r"\1=\2#\2", s, flags=re.I)
    return s


def optimize_html(content: str, theme: str | dict = "simple", custom: dict | None = None) -> str:
    """一键排版优化：清除冗余样式、统一字号色值、段落间距、图片居中、两端对齐。"""
    t = get_theme(theme, custom=custom)
    s = content or ""

    # 清除 Word / 网页粘贴携带的冗余标签与样式
    s = sanitize_html(s)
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
        s = re.sub(rf"<{tag}(?=[\s>])([^>]*)>(.*?)</{tag}>", _sub, s, flags=re.S | re.I)

    _set_style("p", t["p"] + t["body"])
    _set_style("h1", t["h1"])
    _set_style("h2", t["h2"])
    _set_style("h3", t["h3"])
    _set_style("h4", t["h4"])
    _set_style("h5", t["h5"])
    _set_style("h6", t["h6"])
    _set_style("blockquote", t["quote"])
    # 引用块内的段落去掉额外边距并沿用引用配色，链接使用引用内链接样式
    s = re.sub(
        r"(<blockquote[^>]*>)(.*?)(</blockquote>)",
        lambda m: m.group(1) + re.sub(
            r"<a(?=[\s>])[^>]*>", f"<a{_attrs(t['quote_a'])}>",
            re.sub(r"<p(?=[\s>])[^>]*>", f"<p{_attrs(t['quote_p'])}>", m.group(2), flags=re.I),
            flags=re.I,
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
        def _sub(m: re.Match) -> str:
            attrs = re.sub(r"\sstyle\s*=\s*(['\"]).*?\1", "", m.group(1) or "", flags=re.I | re.S)
            return f"<{tag}{attrs}{_attrs(style)}>"
        s = re.sub(rf"<{tag}(?=[\s>])([^>]*)>", _sub, s, flags=re.I)

    # 行内强调、链接、图注、列表与表格补齐内联样式，避免公众号后台粘贴后退回默认样式
    _inline_sub("strong", t["strong"])
    _inline_sub("b", t["strong"])
    _inline_sub("em", t["em"])
    _inline_sub("i", t["em"])
    _inline_sub("del", t["strike"])
    _inline_sub("s", t["strike"])
    _inline_sub("strike", t["strike"])
    _inline_sub("mark", t["mark"])
    _inline_sub("sup", t["sup"])
    _inline_sub("sub", t["sub"])
    _inline_sub("u", t["u"])
    _inline_sub("small", t["small"])
    _inline_sub("kbd", t["kbd"])
    _inline_sub("a", t["a"])
    _inline_sub("figcaption", t["figcaption"])
    _inline_sub("figure", t["figure"])
    _inline_sub("ul", t["ul"])
    _inline_sub("ol", t["ol"])
    _inline_sub("li", t["li"])
    _inline_sub("table", t["table"])
    _inline_sub("caption", t["caption"])
    _inline_sub("tr", t["tr"])
    _inline_sub("th", t["th"])
    _inline_sub("td", t["td"])
    _inline_sub("dl", t["dl"])
    _inline_sub("dt", t["dt"])
    _inline_sub("dd", t["dd"])
    _inline_sub("section", t["section"])
    _inline_sub("video", t["video"])
    _inline_sub("code", t["code"])
    # 列表项内的嵌套列表使用独立样式（li_ul / li_ol）
    def _nested_list_sub(m: re.Match) -> str:
        def _sub_tag(tag: str, style: str, inner: str) -> str:
            return re.sub(
                rf"<{tag}(?=[\s>])([^>]*)>",
                lambda cm: f"<{tag}{re.sub(r'\sstyle\s*=\s*([\'\"]).*?\1', '', cm.group(1) or '', flags=re.I | re.S)}{_attrs(style)}>",
                inner, flags=re.I,
            )
        inner = _sub_tag("ul", t["li_ul"], m.group(2))
        inner = _sub_tag("ol", t["li_ol"], inner)
        return m.group(1) + inner + m.group(3)
    s = re.sub(r"(<li\b[^>]*>)(.*?)(</li>)", _nested_list_sub, s, flags=re.S | re.I)
    # 代码块内的 code 使用独立的 pre_code 样式，而不是继承行内代码底色
    def _pre_code_sub(m: re.Match) -> str:
        def _code_sub(cm: re.Match) -> str:
            attrs = re.sub(r"\sstyle\s*=\s*(['\"]).*?\1", "", cm.group(1) or "", flags=re.I | re.S)
            return f"<code{attrs}{_attrs(t['pre_code'])}>"
        inner = re.sub(r"<code(?=[\s>])([^>]*)>", _code_sub, m.group(2), flags=re.I)
        return m.group(1) + inner + m.group(3)
    s = re.sub(r"(<pre\b[^>]*>)(.*?)(</pre>)", _pre_code_sub, s, flags=re.S | re.I)

    # 外层统一容器（已有容器则替换其 style；内层 section 使用 section 样式）
    if s.startswith("<section"):
        s = re.sub(r"^<section[^>]*>", f"<section{_attrs(t['body'])}>", s, count=1, flags=re.I)
    else:
        s = f"<section{_attrs(t['body'])}>{s}</section>"
    return s.strip()


def styled_inline(content: str, theme: str = "simple") -> str:
    """返回可直接粘贴到富文本编辑器的内联样式 HTML（同 optimize_html）。"""
    return optimize_html(content, theme=theme)


def extract_images(content: str) -> list[dict]:
    """按正文出现顺序提取图片地址，判断来源类型。"""
    result: list[dict] = []
    seen_idx = 0
    for m in re.finditer(r"<img\b([^>]*?)/?>", content or "", flags=re.I | re.S):
        attrs = m.group(1) or ""
        src_m = re.search(r"\bsrc\s*=\s*(['\"])(.*?)\1", attrs, flags=re.I | re.S)
        src = src_m.group(2).strip() if src_m else ""
        if not src:
            continue
        seen_idx += 1
        lower = src.lower()
        if lower.startswith("data:"):
            kind = "data"
        elif lower.startswith(("http://", "https://", "//")):
            kind = "remote"
        else:
            kind = "local"
        result.append({"index": seen_idx, "src": src, "kind": kind})
    return result


def check_wechat_compat(content: str) -> list[dict]:
    """检查正文是否包含公众号后台不兼容或粘贴后易失效的内容。"""
    issues: list[dict] = []
    s = content or ""
    if not plain_text(s).strip() and not extract_images(s):
        issues.append({"level": "error", "code": "empty", "message": "正文为空", "blocking": True})
        return issues

    for img in extract_images(s):
        if img["kind"] == "local":
            issues.append({
                "level": "warning", "code": "local_image", "blocking": True,
                "message": f"第 {img['index']} 张图片为本地地址，粘贴到公众号后台上传后需手动替换",
                "image_index": img["index"], "src": img["src"],
            })
        elif img["kind"] == "data":
            issues.append({
                "level": "warning", "code": "data_image", "blocking": True,
                "message": f"第 {img['index']} 张图片是内嵌 data 地址，公众号后台不接受，请改为上传后的图片地址",
                "image_index": img["index"], "src": img["src"][:80],
            })
        elif img["kind"] == "remote":
            lower = img["src"].lower()
            if "mmbiz.qpic.cn" not in lower:
                issues.append({
                    "level": "warning", "code": "remote_image",
                    "message": f"第 {img['index']} 张图片是外链地址，可能在公众号后台被防盗链拦截",
                    "image_index": img["index"], "src": img["src"][:120],
                })

    if re.search(r"<(script|style|iframe|object|embed|form|input)\b", s, flags=re.I):
        issues.append({"level": "warning", "code": "unsafe_tag",
                       "message": "包含公众号不支持的标签（script/style/iframe/form 等），复制前会自动清除"})
    if re.search(r"\s(class|id)\s*=", s, flags=re.I):
        issues.append({"level": "info", "code": "class_id",
                       "message": "包含 class/id 属性，公众号后台会忽略，建议先「一键排版优化」"})
    if re.search(r"(display\s*:\s*(flex|grid)|position\s*:\s*(fixed|absolute|sticky)|float\s*:|transform\s*:)", s, flags=re.I):
        issues.append({"level": "warning", "code": "unsupported_css",
                       "message": "包含 flex/grid/定位/浮动等样式，公众号后台会过滤，可能导致排版错乱"})
    if re.search(r"(\*\*[^*\n]+\*\*|^#{1,6}\s+\S|\[[^\]]+\]\([^)]+\))", s, flags=re.M):
        issues.append({"level": "warning", "code": "markdown_left",
                       "message": "正文中疑似残留 Markdown 标记，建议使用 Markdown 模式转换后再复制"})
    return issues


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
