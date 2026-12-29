"""单账号微信配置与客户端管理（密钥加密存储、access_token 自动刷新）。"""
from __future__ import annotations

import base64
import os
import threading
import time
from datetime import datetime, timedelta

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from dotenv import load_dotenv
from sqlalchemy.orm import Session
from wechatpy import WeChatClient
from wechatpy.exceptions import WeChatClientException, WeChatException

from db import SessionLocal, WxConfig

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

_KEY_FILE = os.environ.get(
    "WX_SECRET_KEY_FILE", os.path.join(os.path.dirname(__file__), ".wx_secret_key")
)
_ENV_SECRET = os.environ.get("WX_APP_SECRET")
_ENV_APPID = os.environ.get("WX_APP_ID")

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


class CachedTokenWeChatClient(WeChatClient):
    """access_token 持久化到配置表，过期前自动刷新且不回传明文密钥。"""

    def __init__(self, appid: str, secret: str, db: Session | None = None):
        super().__init__(appid, secret)
        self._db = db

    def fetch_access_token(self):
        result = super().fetch_access_token()
        if self._db is not None:
            cfg = get_config(self._db)
            cfg.token = result.get("access_token", "")
            cfg.token_expires_at = datetime.now() + timedelta(seconds=int(result.get("expires_in", 7200)))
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
    """主动刷新 access_token，结果写入配置表。"""
    with SessionLocal() as db:
        client = get_wx_client(db)
        client.session.pop(client.access_token_key, None)
        client.expires_at = None
        result = client.fetch_access_token()
        return {"expires_in": result.get("expires_in", 7200)}


def wx_error_text(exc: Exception) -> str:
    if isinstance(exc, (WeChatException, WeChatClientException)):
        return f"{type(exc).__name__}: {exc}"
    return f"{type(exc).__name__}: {exc}"
