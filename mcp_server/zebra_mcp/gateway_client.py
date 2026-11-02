"""网关最小客户端：两种身份来源。

- 账号密码模式（MCP server 用）：登录拿 token，401 自动重登
- token 模式（小马用）：直接带调用者的 JWT，不登录、不缓存别人的身份
"""
from __future__ import annotations

from typing import Any

import httpx


class GatewayClient:
    def __init__(self, base: str, user: str | None = None, password: str | None = None,
                 token: str | None = None, timeout: float = 30.0):
        self.base = base.rstrip("/")
        self.user = user
        self.password = password
        self._token: str | None = token
        self._http = httpx.Client(timeout=timeout)

    def set_token(self, token: str) -> None:
        self._token = token

    def login(self) -> str:
        if not (self.user and self.password):
            raise RuntimeError("该客户端没有账号密码，无法登录；请直接 set_token")
        r = self._http.post(
            f"{self.base}/rbac/login/access-token",
            json={"username": self.user, "password": self.password},
        )
        r.raise_for_status()
        data = (r.json() or {}).get("data") or {}
        token = data.get("token") or data.get("access_token")
        if not token:
            raise RuntimeError(f"登录未返回 token: {r.text[:200]}")
        self._token = token
        return token

    @property
    def token(self) -> str:
        return self._token or self.login()

    def call(self, method: str, path: str, *, params: dict, query: dict, body: Any) -> dict:
        url = path
        for k, v in (params or {}).items():
            url = url.replace("{" + k + "}", str(v))

        def _do() -> httpx.Response:
            return self._http.request(
                method, f"{self.base}{url}",
                headers={"Authorization": f"Bearer {self.token}"},
                params=query or None,
                json=body if body is not None else None,
            )

        r = _do()
        if r.status_code == 401 and self.user and self.password:   # token 过期，重登一次
            self.login()
            r = _do()
        try:
            payload = r.json()
        except Exception:                                  # noqa: BLE001
            payload = {"raw": r.text[:2000]}
        return {"http_status": r.status_code, "body": payload}
