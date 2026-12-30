"""单账号微信配置与客户端管理（密钥加密存储、access_token 自动刷新）。"""
from __future__ import annotations

import base64
import os
import sys
import threading
import time
from datetime import datetime, timedelta

import requests
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from dotenv import load_dotenv
from sqlalchemy.orm import Session
from wechatpy import WeChatClient
from wechatpy.exceptions import WeChatClientException, WeChatException

STABLE_TOKEN_URL = "https://api.weixin.qq.com/cgi-bin/stable_token"
# 微信常见错误码 → 大白话提示 + 解决建议
WX_ERROR_HINTS = {
    40001: ("AppSecret 无效或 access_token 已失效", "请核对公众号 AppSecret，或点击「刷新 Token」后重试"),
    40013: ("AppID 无效", "请检查公众号 AppID 是否填写正确"),
    40002: ("凭证类型不合法", "请确认使用公众号的 AppID / AppSecret"),
    40164: ("当前服务器 IP 不在微信白名单中", "在公众号后台「基本配置 → IP 白名单」中添加本机公网 IP"),
    41001: ("缺少 access_token", "请点击「刷新 Token」后重试"),
    42001: ("access_token 已过期", "请点击「刷新 Token」后重试"),
    45009: ("今日接口调用次数已用完", "请次日再试，或减少频繁刷新/拉取操作"),
    45015: ("超过群发时间限制或当日群发次数已用完", "个人订阅号每日仅可群发 1 次，请次日再试"),
    48001: ("当前公众号无此接口权限", "未认证订阅号无法使用素材/群发 API，可使用「一键复制排版」粘贴到公众号后台"),
    40007: ("media_id 无效", "封面或图文素材已被删除，请重新上传封面并同步素材"),
    40008: ("消息类型不合法", "请重新同步图文素材后再发布"),
    40132: ("封面图 media_id 无效或图片不合规", "请重新上传符合 2.35:1 比例的封面图"),
    50005: ("群发消息已超出限制", "请检查公众号群发额度或稍后重试"),
    45028: ("素材数量已达上限", "请清理微信永久素材后重试"),
}

from db import SessionLocal, WxConfig

DATA_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(DATA_DIR, ".env"))

_KEY_FILE = os.environ.get(
    "WX_SECRET_KEY_FILE", os.path.join(DATA_DIR, ".wx_secret_key")
)
_ENV_SECRET = os.environ.get("WX_APP_SECRET") or os.environ.get("WECHAT_APP_SECRET")
_ENV_APPID = os.environ.get("WX_APP_ID") or os.environ.get("WECHAT_APP_ID")

_lock = threading.Lock()
_client: WeChatClient | None = None
_client_signature: tuple[str, str] | None = None


def _get_fernet() -> Fernet:
    """从环境变量 WX_SECRET_KEY 或本地随机密钥文件派生 Fernet 密钥。"""
    env_key = os.environ.get("WX_SECRET_KEY")
    if env_key:
        material = env_key.encode("utf-8")
    else:
        if not os.path.exists(_KEY_FILE):
            with open(_KEY_FILE, "wb") as f:
                f.write(os.urandom(32))
            try:
                os.chmod(_KEY_FILE, 0o600)
            except OSError:
                pass
        with open(_KEY_FILE, "rb") as f:
            material = f.read()
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"wx_publish_secret_salt",
        iterations=200_000,
    )
    return Fernet(base64.urlsafe_b64encode(kdf.derive(material)))


def encrypt_secret(secret: str) -> str:
    return _get_fernet().encrypt(secret.encode("utf-8")).decode("ascii")


def decrypt_secret(enc: str) -> str:
    try:
        return _get_fernet().decrypt(enc.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise RuntimeError("无法解密 AppSecret，请检查 WX_SECRET_KEY 或重新配置账号") from exc


def get_config(db: Session) -> WxConfig:
    cfg = db.get(WxConfig, 1)
    if cfg is None:
        cfg = WxConfig(id=1)
        db.add(cfg)
        db.commit()
        db.refresh(cfg)
    return cfg


def get_credentials(db: Session) -> tuple[str, str]:
    """返回 (app_id, app_secret)。环境变量优先，其次数据库密文。"""
    cfg = get_config(db)
    app_id = _ENV_APPID or cfg.app_id or ""
    if _ENV_SECRET:
        secret = _ENV_SECRET
    elif cfg.app_secret_enc:
        secret = decrypt_secret(cfg.app_secret_enc)
    else:
        secret = ""
    return app_id, secret


def save_config(db: Session, app_id: str, app_secret: str | None = None) -> WxConfig:
    cfg = get_config(db)
    cfg.app_id = app_id.strip()
    if app_secret:
        cfg.app_secret_enc = encrypt_secret(app_secret.strip())
    cfg.token = ""
    cfg.token_expires_at = None
    db.commit()
    db.refresh(cfg)
    invalidate_client()
    return cfg


def config_status(db: Session) -> dict:
    cfg = get_config(db)
    app_id = _ENV_APPID or cfg.app_id or ""
    has_secret = bool(_ENV_SECRET or cfg.app_secret_enc)
    return {
        "app_id": app_id,
        "configured": bool(app_id and has_secret),
        "secret_source": "env" if _ENV_SECRET else ("database" if cfg.app_secret_enc else "none"),
        "token_valid": bool(cfg.token and cfg.token_expires_at and cfg.token_expires_at > datetime.now() + timedelta(minutes=5)),
        "token_expires_at": cfg.token_expires_at.strftime("%Y-%m-%d %H:%M:%S") if cfg.token_expires_at else None,
    }


def fetch_stable_token(appid: str, secret: str, force_refresh: bool = False) -> dict:
    """调用微信稳定版 access_token 接口，避免并发刷新互相覆盖。"""
    resp = requests.post(
        STABLE_TOKEN_URL,
        json={
            "grant_type": "client_credential",
            "appid": appid,
            "secret": secret,
            "force_refresh": force_refresh,
        },
        timeout=10,
    )
    resp.raise_for_status()
    result = resp.json()
    errcode = int(result.get("errcode", 0) or 0)
    if errcode in (40001, 42001) and not force_refresh:
        # token 失效时强制刷新一次，业务层无感知
        return fetch_stable_token(appid, secret, force_refresh=True)
    if errcode:
        raise WeChatClientException(errcode, result.get("errmsg", str(errcode)))
    return result


class CachedTokenWeChatClient(WeChatClient):
    """稳定版 token + 内存/SQLite 双层缓存；40001/42001 自动强制刷新并重试。"""

    def __init__(self, appid: str, secret: str, db: Session | None = None):
        super().__init__(appid, secret, auto_retry=True)
        self._db = db

    def fetch_access_token(self, force_refresh: bool = False):
        result = fetch_stable_token(self.appid, self.secret, force_refresh=force_refresh)
        token = result.get("access_token", "")
        expires_in = int(result.get("expires_in", 7200))
        self.session.set(self.access_token_key, token, expires_in)
        self.expires_at = time.time() + expires_in
        if self._db is not None:
            cfg = get_config(self._db)
            cfg.token = token
            cfg.token_expires_at = datetime.now() + timedelta(seconds=expires_in)
            self._db.commit()
        return result


def invalidate_client() -> None:
    global _client, _client_signature
    with _lock:
        _client = None
        _client_signature = None


def get_wx_client(db: Session | None = None) -> WeChatClient:
    """获取（按需重建）微信客户端；配置变更后自动重建。"""
    global _client, _client_signature
    own_db = db is None
    session = db or SessionLocal()
    try:
        app_id, secret = get_credentials(session)
    finally:
        if own_db:
            session.close()
    if not app_id or not secret:
        raise RuntimeError("尚未配置公众号 AppID / AppSecret，请先在页面填写配置")

    signature = (app_id, secret)
    with _lock:
        if _client is None or _client_signature != signature:
            client_db = None if own_db else db
            cfg = None
            if client_db is not None:
                cfg = get_config(client_db)
                if cfg.token and cfg.token_expires_at and cfg.token_expires_at > datetime.now() + timedelta(minutes=5):
                    # 复用数据库中仍有效的 token
                    client = CachedTokenWeChatClient(app_id, secret, client_db)
                    client.session.set(client.access_token_key, cfg.token,
                                       int((cfg.token_expires_at - datetime.now()).total_seconds()))
                    client.expires_at = cfg.token_expires_at.timestamp()
                else:
                    client = CachedTokenWeChatClient(app_id, secret, client_db)
            else:
                client = CachedTokenWeChatClient(app_id, secret, None)
                with SessionLocal() as fresh_db:
                    cfg = get_config(fresh_db)
                    if cfg.token and cfg.token_expires_at and cfg.token_expires_at > datetime.now() + timedelta(minutes=5):
                        client.session.set(client.access_token_key, cfg.token,
                                           int((cfg.token_expires_at - datetime.now()).total_seconds()))
                        client.expires_at = cfg.token_expires_at.timestamp()
            _client = client
            _client_signature = signature
        return _client


def refresh_token() -> dict:
    """主动强制刷新 access_token，结果写入配置表并同步内存缓存。"""
    global _client
    with SessionLocal() as db:
        client = get_wx_client(db)
        result = client.fetch_access_token(force_refresh=True)
        return {"expires_in": result.get("expires_in", 7200), "token_valid": True}


def wx_error_text(exc: Exception) -> str:
    """把微信接口错误码翻译为大白话提示 + 解决建议。"""
    errcode = getattr(exc, "errcode", None)
    try:
        errcode = int(errcode) if errcode is not None else None
    except (TypeError, ValueError):
        errcode = None
    if errcode in WX_ERROR_HINTS:
        title, advice = WX_ERROR_HINTS[errcode]
        return f"{title}（错误码 {errcode}）。建议：{advice}"
    if isinstance(exc, (WeChatException, WeChatClientException)):
        detail = getattr(exc, "errmsg", None) or str(exc)
        return f"微信接口错误：{detail}（错误码 {errcode}）" if errcode else f"微信接口错误：{detail}"
    return f"{type(exc).__name__}: {exc}"
