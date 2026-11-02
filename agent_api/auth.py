"""控制面 API 的鉴权：复用 RBAC 的 JWT。

三件事：
1. 校验 JWT 签名（与 ZebraRBAC / ZebraGateway 同一个 HS256 secret）
2. 用调用者自己的 token 去 RBAC 拉权限（/api/authorization），按接口要求检查权限点
3. 结果按 (sub, exp) 缓存 60 秒，避免每次请求都打 RBAC

权限点约定（与工具面的 perm 同构，便于一处授权两处生效）：
    agent:read              看事件/审批/审计
    agent:incident:write    开事件、推进状态
    agent:approval:decide   批准或驳回写操作（**agent 身份不应拥有**）
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable

import httpx
import jwt
from fastapi import Header, HTTPException

ROOT = Path(__file__).resolve().parents[1]


def _load_secret() -> str:
    if os.environ.get("ZEBRA_JWT_SECRET"):
        return os.environ["ZEBRA_JWT_SECRET"]
    for candidate in (ROOT / "deploy" / ".env", ROOT / "deploy" / "local" / "stack.env"):
        if not candidate.exists():
            continue
        for line in candidate.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(("JWT_SECRET=", "export JWT_SECRET=")):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("找不到 JWT_SECRET（deploy/.env 或环境变量 ZEBRA_JWT_SECRET）")


JWT_SECRET = _load_secret()
RBAC_BASE = os.environ.get("ZEBRA_RBAC_BASE", "http://127.0.0.1:4122")

_cache: dict[str, tuple[float, dict]] = {}
CACHE_TTL = 60.0


class Principal:
    def __init__(self, sub: str, perms: dict):
        self.sub = sub
        self.perms = perms

    @property
    def is_all(self) -> bool:
        return bool((self.perms.get("permissions") or {}).get("all"))

    def has(self, perm: str) -> bool:
        p = self.perms.get("permissions") or {}
        if p.get("all"):
            return True
        return perm in (p.get("functions") or [])

    def describe(self) -> dict:
        return {"sub": self.sub,
                "roles_all": bool((self.perms.get("roles") or {}).get("all")),
                "perms_all": self.is_all}


def fetch_perms(token: str) -> dict:
    with httpx.Client(timeout=10) as c:
        r = c.get(f"{RBAC_BASE}/api/authorization", headers={"Authorization": f"Bearer {token}"})
    if r.status_code != 200:
        raise HTTPException(401, f"RBAC 拒绝：{r.status_code}")
    return (r.json() or {}).get("data") or {}


def principal_from_header(authorization: str | None) -> Principal:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "缺少 Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "token 已过期")
    except jwt.InvalidTokenError as exc:
        raise HTTPException(401, f"token 无效：{exc}")

    sub = str(payload.get("sub") or "")
    key = f"{sub}:{payload.get('exp')}"
    now = time.time()
    hit = _cache.get(key)
    if hit and now - hit[0] < CACHE_TTL:
        return Principal(sub, hit[1])

    perms = fetch_perms(token)
    _cache[key] = (now, perms)
    return Principal(sub, perms)


def require(perm: str) -> Callable[..., Principal]:
    """FastAPI 依赖：校验身份 + 指定权限点。"""
    def dep(authorization: str | None = Header(default=None)) -> Principal:
        p = principal_from_header(authorization)
        if not p.has(perm):
            raise HTTPException(403, f"缺少权限点 {perm}")
        return p
    return dep
