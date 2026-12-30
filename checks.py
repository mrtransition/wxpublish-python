"""发布前内容检查：公众号兼容性、错别字、标题/摘要限制与敏感词提醒。"""
from __future__ import annotations

import re

from ai import _local_typo_check
from formatter import check_wechat_compat, extract_images, plain_text

# 广告法/平台常见高风险词（仅提醒，不强制拦截）
SENSITIVE_WORDS = [
    "最佳", "第一", "顶级", "绝对", "国家级", "世界级", "唯一", "100%", "永久",
    "根治", "包治", "特效", "万能", "零风险", "稳赚不赔", "最强", "史上最",
]


def check_content(title: str, digest: str, content: str) -> dict:
    issues = check_wechat_compat(content)
    title = (title or "").strip()
    digest = (digest or "").strip()
    text = plain_text(content)

    if not title:
        issues.append({"level": "warning", "code": "title_empty", "message": "标题为空，公众号发布前必须填写标题"})
    elif len(title) > 64:
        issues.append({"level": "warning", "code": "title_long",
                       "message": f"标题 {len(title)} 字，公众号标题上限为 64 字"})

    if not digest:
        issues.append({"level": "info", "code": "digest_empty",
                       "message": "未填写摘要，发布时会自动截取正文前 120 字"})
    elif len(digest) > 120:
        issues.append({"level": "warning", "code": "digest_long",
                       "message": f"摘要 {len(digest)} 字，建议控制在 120 字以内"})

    typo = _local_typo_check(text)
    for err in typo.get("errors", []):
        issues.append({
            "level": "warning", "code": "typo",
            "message": f"疑似{err.get('type', '错别字')}：{err.get('from')} → {err.get('to')}",
        })

    check_text = f"{title}\n{digest}\n{text}"
    for word in SENSITIVE_WORDS:
        if word in check_text:
            issues.append({
                "level": "warning", "code": "sensitive_word",
                "message": f"包含可能触发审核/广告法风险词：「{word}」，请确认是否必要",
            })

    images = extract_images(content)
    stats = {
        "chars": len(re.sub(r"\s+", "", text)),
        "paragraphs": len([p for p in re.split(r"\n{1,}", text) if p.strip()]),
        "images": len(images),
        "local_images": len([i for i in images if i["kind"] in ("local", "data")]),
    }
    return {"issues": issues, "images": images, "stats": stats}
