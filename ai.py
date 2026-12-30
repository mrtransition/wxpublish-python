"""AI 助手：标题优化、内容润色、智能摘要、错别字校对。

支持任意 OpenAI 兼容接口（OpenAI / DeepSeek / 通义 / 本地 vLLM 等），通过
环境变量或数据库配置 base_url / api_key / model。未配置时自动降级到本地规则实现，
保证「智能摘要」「错别字校对」始终可用。
"""
from __future__ import annotations

import os
import re
from typing import Optional

import requests

# 常见错别字 / 不规范写法 → 正确写法（本地规则降级用，可自行扩充）
_TYPO_MAP = {
    "帐号": "账号", "账户名": "账号", "登陆": "登录", "做为": "作为",
    "其它": "其他", "按装": "安装", "己经": "已经", "在次": "再次",
    "报导": "报道", "部份": "部分", "平果": "苹果", "兰球": "篮球",
    "既使": "即使", "不只": "不止", "凑和": "凑合", "末班": "末班",
    "啰嗦重复": "啰嗦", "既将": "即将", "不径而走": "不胫而走",
}
# 常见冗余/口语化表达提示（校对建议）
_TYPO_HINTS = {
    "的地得": "检查「的/地/得」用法是否准确",
    "已经已经": "存在重复词，建议删去其一",
    "其实其实": "存在重复词",
    "因为所以因为": "关联词重复",
}


def _local_typo_check(text: str) -> dict:
    """本地规则错别字校对：返回错误列表与修正后文本。"""
    errors: list[dict] = []
    fixed = text or ""
    for wrong, right in _TYPO_MAP.items():
        if wrong in fixed:
            count = fixed.count(wrong)
            errors.append({"type": "错别字", "from": wrong, "to": right, "count": count})
            fixed = fixed.replace(wrong, right)
    for phrase, hint in _TYPO_HINTS.items():
        # 简单重复检测
        m = re.search(r"([\u4e00-\u9fa5]{2})\1", fixed)
        if m and not any(e["from"] == m.group(1) for e in errors):
            errors.append({"type": "疑似重复", "from": m.group(1) + m.group(1), "to": m.group(1), "count": 1, "hint": hint})
    return {"errors": errors, "fixed": fixed}


def _local_summary(text: str, limit: int = 120) -> str:
    """本地智能摘要：去标签、压缩空白、截断到 limit 字。"""
    plain = re.sub(r"<[^>]+>", "", text or "")
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain[:limit]


class AIAssistant:
    """OpenAI 兼容的 AI 调用封装；请求失败或未配置时抛异常由调用方降级。"""

    def __init__(self, base_url: str, api_key: str, model: str):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key
        self.model = model

    def chat(self, messages: list[dict], temperature: float = 0.7, max_tokens: int = 1200) -> str:
        if not self.api_key or not self.base_url:
            raise RuntimeError("未配置 AI 接口")
        resp = requests.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            json={"model": self.model, "messages": messages,
                  "temperature": temperature, "max_tokens": max_tokens},
            timeout=60,
        )
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"].strip()


def get_ai_config(db=None) -> dict:
    """读取 AI 配置：环境变量优先，其次数据库 app_setting；密钥加密保存。"""
    base_url = os.environ.get("AI_BASE_URL", "")
    api_key = os.environ.get("AI_API_KEY", "")
    model = os.environ.get("AI_MODEL", "")
    key_enc = ""
    if db is not None:
        try:
            from db import get_setting
            base_url = base_url or get_setting(db, "ai_base_url", "")
            model = model or get_setting(db, "ai_model", "")
            key_enc = get_setting(db, "ai_api_key_enc", "")
        except Exception:
            pass
    if not api_key and key_enc:
        try:
            from wx_client import decrypt_secret
            api_key = decrypt_secret(key_enc)
        except Exception:
            api_key = ""
    return {
        "base_url": base_url,
        "api_key": api_key,
        "model": model or "gpt-4o-mini",
        "source": "env" if (os.environ.get("AI_API_KEY") or os.environ.get("AI_BASE_URL")) else ("database" if (base_url or key_enc) else "none"),
    }


def save_ai_config(db, base_url: str, api_key: str | None, model: str, clear_key: bool = False) -> None:
    from db import set_setting
    from wx_client import encrypt_secret
    set_setting(db, "ai_base_url", (base_url or "").strip())
    set_setting(db, "ai_model", (model or "").strip() or "gpt-4o-mini")
    if clear_key:
        set_setting(db, "ai_api_key_enc", "")
    elif api_key and api_key.strip():
        set_setting(db, "ai_api_key_enc", encrypt_secret(api_key.strip()))
    db.commit()


def _ai_config(db=None) -> Optional[AIAssistant]:
    cfg = get_ai_config(db)
    if not (cfg["base_url"] and cfg["api_key"]):
        return None
    return AIAssistant(cfg["base_url"], cfg["api_key"], cfg["model"])


def generate_titles(topic: str, n: int = 5, db=None) -> list[str]:
    """标题优化：输入主题生成多个备选标题。"""
    assistant = _ai_config(db)
    if assistant is None:
        # 本地降级：套用常见公众号标题句式
        tpls = [
            f"{topic}，你不得不知道的 3 件事",
            f"关于{topic}，说点不一样的",
            f"别再踩坑了：{topic}的真相",
            f"{topic}最全指南（建议收藏）",
            f"普通人也能学会的{topic}方法",
        ]
        return tpls[:n]
    resp = assistant.chat([
        {"role": "system", "content": "你是微信公众号标题专家，擅长写出高点击率、口语化、有悬念或利益点的标题。只输出标题，每行一个，不要编号与解释。"},
        {"role": "user", "content": f"请为主题「{topic}」生成 {n} 个备选标题"},
    ])
    titles = [t.lstrip("0123456789.、- ").strip() for t in resp.splitlines() if t.strip()]
    return titles[:n] or [f"{topic}"]


def polish_content(content: str, db=None) -> str:
    """内容润色：优化表达，适配公众号阅读文风。"""
    plain = re.sub(r"<[^>]+>", "", content or "").strip()
    assistant = _ai_config(db)
    if assistant is None:
        return content or ""
    resp = assistant.chat([
        {"role": "system", "content": "你是公众号内容编辑，润色文字使其更通顺、口语化、有节奏，保留原意与关键信息，直接输出润色后的正文（纯文本，不要任何解释）。"},
        {"role": "user", "content": plain},
    ])
    return resp or content


def polish_structured(content: str, db=None) -> dict:
    """尽量保留段落/标题/图片结构的润色：仅替换文本块内容，图片与标签结构不变。

    返回 {"text": 纯文本润色结果, "html": 保留结构后的 HTML}；无 AI 或非 HTML 时 html 为 None。
    """
    import html as html_lib

    plain_all = re.sub(r"<[^>]+>", "", content or "").strip()
    assistant = _ai_config(db)
    if assistant is None:
        return {"text": content or "", "html": None}
    if not re.search(r"<(p|h[2-6]|li)\b", content or "", flags=re.I):
        return {"text": polish_content(content, db=db), "html": None}

    blocks: list[dict] = []
    block_re = re.compile(r"<(p|h[2-6]|li)([^>]*)>(.*?)</\1>", flags=re.S | re.I)

    def _collect(m: re.Match) -> str:
        inner = re.sub(r"<[^>]+>", "", m.group(3))
        inner = html_lib.unescape(inner).strip()
        if not inner:
            return m.group(0)
        token = f"@@BLOCK{len(blocks)}@@"
        blocks.append({"tag": m.group(1), "attrs": m.group(2), "text": inner})
        return f"<{m.group(1)}{m.group(2)}>{token}</{m.group(1)}>"

    marked = block_re.sub(_collect, content or "")
    if not blocks:
        return {"text": polish_content(content, db=db), "html": None}
    numbered = "\n".join(f"[{i + 1}] {b['text']}" for i, b in enumerate(blocks))
    try:
        resp = assistant.chat([
            {"role": "system", "content": "你是公众号内容编辑。下面每段带有 [编号] 前缀，请逐段润色使其更通顺、口语化、有节奏，保留原意，不要合并段落，不要新增或删除段落。必须按相同编号逐行输出，格式为 [编号] 润色后的段落，不要解释。"},
            {"role": "user", "content": numbered},
        ], temperature=0.5, max_tokens=2000)
    except Exception:
        return {"text": content or "", "html": None}

    parsed: dict[int, str] = {}
    for line in resp.splitlines():
        m = re.match(r"^\s*\[?(\d+)\]?[.、:：\s]\s*(.*\S)\s*$", line)
        if m:
            idx = int(m.group(1))
            if 1 <= idx <= len(blocks):
                parsed[idx] = m.group(2).strip()
    if not parsed:
        return {"text": resp.strip() or plain_all, "html": None}
    result_html = marked
    polished_texts: list[str] = []
    for i, b in enumerate(blocks, start=1):
        new_text = parsed.get(i, b["text"])
        polished_texts.append(new_text)
        result_html = result_html.replace(f"@@BLOCK{i - 1}@@", html_lib.escape(new_text))
    return {"text": "\n".join(polished_texts), "html": result_html}


def summarize(content: str, limit: int = 120, db=None) -> str:
    """智能摘要：优先 AI，否则本地截断。"""
    plain = re.sub(r"<[^>]+>", "", content or "").strip()
    assistant = _ai_config(db)
    if assistant is None:
        return _local_summary(content, limit)
    try:
        resp = assistant.chat([
            {"role": "system", "content": f"你是摘要助手，用不超过 {limit} 字概括以下内容，直接输出摘要。"},
            {"role": "user", "content": plain},
        ], max_tokens=200)
        return resp[:limit]
    except Exception:
        return _local_summary(content, limit)


def proofread(content: str, db=None) -> dict:
    """错别字校对：返回 {errors, fixed}。优先 AI，否则本地规则。"""
    plain = re.sub(r"<[^>]+>", "", content or "").strip()
    assistant = _ai_config(db)
    if assistant is None:
        return _local_typo_check(plain)
    try:
        resp = assistant.chat([
            {"role": "system", "content": "你是校对助手。请找出文字中的错别字与明显语病，用 JSON 返回：{\"errors\":[{\"from\":\"原文\",\"to\":\"修正\",\"reason\":\"原因\"}],\"fixed\":\"修正后的全文\"}，只输出 JSON。"},
            {"role": "user", "content": plain},
        ], temperature=0.2)
        import json
        data = json.loads(resp)
        return {"errors": data.get("errors", []), "fixed": data.get("fixed", plain)}
    except Exception:
        return _local_typo_check(plain)
