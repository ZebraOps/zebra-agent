"""模型 key 的静态加密。

主密钥来源（按优先级）：
1. 环境变量 ZEBRA_SECRET_KEY
2. deploy/.env 的 ZEBRA_SECRET_KEY
3. 退化到 deploy/.env 里已有的 JWT_SECRET（同一台机器、同一个库；没有就报错）

Fernet 要求 32 字节 urlsafe base64 的 key，所以对主密钥做 sha256 后转 base64。
"""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

ROOT = Path(__file__).resolve().parents[1]


def _read_env_file() -> dict[str, str]:
    out: dict[str, str] = {}
    env_file = ROOT / "deploy" / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def _master_secret() -> str:
    secret = os.environ.get("ZEBRA_SECRET_KEY") or _read_env_file().get("ZEBRA_SECRET_KEY")
    if not secret:
        secret = _read_env_file().get("JWT_SECRET")
    if not secret:
        raise RuntimeError("缺少主密钥：请在 deploy/.env 设置 ZEBRA_SECRET_KEY（或 JWT_SECRET）")
    return secret


def _fernet() -> Fernet:
    digest = hashlib.sha256(_master_secret().encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(plain: str) -> str:
    return _fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt(cipher: str) -> str:
    try:
        return _fernet().decrypt(cipher.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise RuntimeError("模型 key 解密失败：主密钥变了或密文损坏") from exc


def mask(plain: str | None) -> str:
    if not plain:
        return ""
    if len(plain) <= 4:
        return "***"
    return f"{plain[:3]}***{plain[-4:]}"
