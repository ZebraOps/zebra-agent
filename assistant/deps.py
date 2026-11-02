"""FastAPI 依赖：JWT + 权限点 + 原始 token。

单独成一个模块，避免 api.py 与 model_api.py 互相 import 造成循环。
"""
from __future__ import annotations

from fastapi import Header, HTTPException

from agent_api.auth import Principal, principal_from_header


def current(authorization: str | None = Header(default=None)) -> tuple[Principal, str]:
    """校验 JWT 与 agent:read，同时交出原始 token（工具调用要用它）。"""
    p = principal_from_header(authorization)
    if not p.has("agent:read"):
        raise HTTPException(403, "缺少权限点 agent:read")
    token = (authorization or "").partition(" ")[2].strip()
    if not token:
        raise HTTPException(401, "Bearer token 为空")
    return p, token
