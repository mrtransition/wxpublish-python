"""公众号排版主题库、Markdown 转换与一键排版优化。

输出均为带内联样式的 HTML，保证「一键复制排版」粘贴到公众号后台时零失真。
"""
from __future__ import annotations

import html
import re

from markdown_it import MarkdownIt

# 默认样式覆盖微信公众号编辑器支持的常用排版要素：
# 标题 H1-H4、段落、加粗/斜体/链接、引用与引用内文字、列表、图片与图注、
# 分割线、行内代码/代码块、表格（表头/单元格）。
_BASE_STYLES: dict[str, str] = {
    "body": "font-size:15px;line-height:1.75;color:#3f3f3f;text-align:justify;letter-spacing:.5px;",
    "p": "margin:0 0 1.5em;",
    "h1": "font-size:22px;font-weight:bold;color:#191919;line-height:1.4;margin:1.6em 0 .8em;",
    "h2": "font-size:18px;font-weight:bold;color:#191919;line-height:1.5;margin:1.8em 0 .8em;padding-left:10px;border-left:3px solid #333;",
    "h3": "font-size:16px;font-weight:bold;color:#333;line-height:1.5;margin:1.5em 0 .6em;",
    "h4": "font-size:15px;font-weight:bold;color:#333;line-height:1.6;margin:1.3em 0 .5em;",
    "strong": "font-weight:bold;color:#191919;",
    "em": "font-style:italic;color:inherit;",
    "a": "color:#333333;text-decoration:underline;",
    "quote": "margin:1.2em 0;padding:10px 14px;border-left:4px solid #999;background:#fafafa;color:#666;",
    "quote_p": "margin:0;font-size:14px;line-height:1.75;color:inherit;text-align:justify;",
    "ul": "margin:0 0 1.5em;padding-left:1.8em;list-style:disc;",
    "ol": "margin:0 0 1.5em;padding-left:1.8em;list-style:decimal;",
    "li": "margin:0 0 .5em;line-height:1.75;",
    "img": "max-width:100%;display:block;margin:12px auto;border-radius:4px;",
    "figcaption": "font-size:12px;color:#999;text-align:center;line-height:1.6;margin:-4px 0 1.4em;",
    "hr": "border:none;border-top:1px solid #e8e8e8;margin:1.8em 0;",
    "code": "background:#f5f5f5;padding:2px 5px;border-radius:3px;font-size:14px;",
    "pre": "background:#f7f7f7;padding:12px;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.6;",
    "pre_code": "background:transparent;color:inherit;padding:0;font-size:13px;line-height:1.6;",
    "table": "width:100%;border-collapse:collapse;margin:1.2em 0;font-size:14px;",
    "th": "border:1px solid #d9d9d9;padding:6px 8px;background:#f7f7f7;text-align:left;",
    "td": "border:1px solid #d9d9d9;padding:6px 8px;",
}

STYLE_KEYS = tuple(_BASE_STYLES.keys()) + ("accent",)
"""可自定义样式项：body/p/h1-h4/strong/em/a/quote/quote_p/ul/ol/li/img/figcaption/
hr/code/pre/pre_code/table/th/td 为 CSS 内联声明，accent 为主题强调色。"""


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
}

_MD = MarkdownIt("commonmark", {"html": True, "linkify": True, "breaks": True}).enable(["table", "strikethrough"])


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
    _set_style("h5", t["h4"])
    _set_style("h6", t["h4"])
    _set_style("blockquote", t["quote"])
    # 引用块内的段落去掉额外边距并沿用引用配色
    s = re.sub(
        r"(<blockquote[^>]*>)(.*?)(</blockquote>)",
        lambda m: m.group(1) + re.sub(
            r"<p(?=[\s>])[^>]*>", f"<p{_attrs(t['quote_p'])}>", m.group(2), flags=re.I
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
    _inline_sub("a", t["a"])
    _inline_sub("figcaption", t["figcaption"])
    _inline_sub("ul", t["ul"])
    _inline_sub("ol", t["ol"])
    _inline_sub("li", t["li"])
    _inline_sub("table", t["table"])
    _inline_sub("th", t["th"])
    _inline_sub("td", t["td"])
    _inline_sub("code", t["code"])
    # 代码块内的 code 使用独立的 pre_code 样式，而不是继承行内代码底色
    def _pre_code_sub(m: re.Match) -> str:
        def _code_sub(cm: re.Match) -> str:
            attrs = re.sub(r"\sstyle\s*=\s*(['\"]).*?\1", "", cm.group(1) or "", flags=re.I | re.S)
            return f"<code{attrs}{_attrs(t['pre_code'])}>"
        inner = re.sub(r"<code(?=[\s>])([^>]*)>", _code_sub, m.group(2), flags=re.I)
        return m.group(1) + inner + m.group(3)
    s = re.sub(r"(<pre\b[^>]*>)(.*?)(</pre>)", _pre_code_sub, s, flags=re.S | re.I)

    # 外层统一容器（已有容器则替换其 style）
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
