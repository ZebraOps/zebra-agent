"""ZebraOps MCP Server —— 把契约收敛出的 24 个工具暴露给 AI Agent。

设计约束（来自系列第 4 篇的四条边界）：
- agent 不直连数据库 / K8s，一切动作都走网关的 HTTP 接口
- 授权用「发起人的 token」：server 自己登录拿 token，网关再做 RBAC 校验
- 写操作默认关闭，只有 ZEBRA_ALLOW_WRITE=1 才暴露；destructive 永不在 v1 暴露
- 每次调用落一条审计（JSONL，后续接 PG 的 agent_tool_call 表）
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import yaml
# 兼容 mcp 1.x / 2.x：2.x 把 FastMCP 更名为 MCPServer，且构造参数不同
try:                                    # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Backend
    _V2 = True
except ImportError:                     # mcp < 2
    from mcp.server.fastmcp import FastMCP as _Backend
    _V2 = False


def make_server(name: str, instructions: str):
    return _Backend(name=name, instructions=instructions) if _V2 else _Backend(name, instructions=instructions)

ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = Path(os.environ.get("ZEBRA_CATALOG", ROOT / "tools" / "catalog.yaml"))
GATEWAY = os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121")
USER = os.environ.get("ZEBRA_USER", "admin")
PASSWORD = os.environ.get("ZEBRA_PASSWORD", "admin")
ALLOW_WRITE = os.environ.get("ZEBRA_ALLOW_WRITE", "0") == "1"
AUDIT_LOG = Path(os.environ.get("ZEBRA_AUDIT_LOG", ROOT / "logs" / "tool_calls.jsonl"))

RISK_RANK = {"read": 0, "write": 1, "destructive": 2}


class GatewayClient:
    """最小化的网关客户端：登录、缓存 token、401 自动重登。"""

    def __init__(self, base: str, user: str, password: str, timeout: float = 30.0):
        self.base = base.rstrip("/")
        self.user = user
        self.password = password
        self._token: str | None = None
        self._http = httpx.Client(timeout=timeout)

    def login(self) -> str:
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
        if r.status_code == 401:          # token 过期，重登一次
            self.login()
            r = _do()
        try:
            payload = r.json()
        except Exception:
            payload = {"raw": r.text[:2000]}
        return {"http_status": r.status_code, "body": payload}


def load_catalog() -> dict:
    if not CATALOG_PATH.exists():
        raise SystemExit(f"找不到工具目录 {CATALOG_PATH}，先跑 python tools/gen_catalog.py")
    return yaml.safe_load(CATALOG_PATH.read_text(encoding="utf-8"))


def audit(record: dict) -> None:
    AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
    with AUDIT_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def make_tool_impl(tool: dict, client: GatewayClient):
    """为单个工具生成实现：一个资源一个工具，动作用 action 参数选择。"""
    exposed = [
        a for a in tool["actions"]
        if a["risk"] == "read" or (ALLOW_WRITE and a["risk"] == "write")
    ]
    by_id = {a["id"]: a for a in exposed}
    if not by_id:
        return None

    desc_lines = [
        f"【{tool['service']} · {tool['resource']}】风险上限：{tool['risk_max']}",
        "可用 action：" + "、".join(
            f"{a['id']}({a['method']} {a['path']}, {a['risk']})" for a in exposed
        ),
    ]

    def impl(action: str, params: dict | None = None,
             query: dict | None = None, body: dict | None = None) -> dict:
        spec = by_id.get(action)
        if spec is None:
            return {
                "error": f"未知 action: {action}",
                "available": list(by_id),
            }
        missing = [p for p in spec["params"] if p not in (params or {})]
        if missing:
            return {"error": f"缺少路径参数: {missing}", "action": action}

        started = time.time()
        result = client.call(spec["method"], spec.get("gw_path") or spec["path"],
                             params=params or {}, query=query or {}, body=body)
        audit({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "tool": tool["name"],
            "action": action,
            "perm": spec["perm"],
            "risk": spec["risk"],
            "method": spec["method"],
            "path": spec.get("gw_path") or spec["path"],
            "params": params or {},
            "query": query or {},
            "http_status": result["http_status"],
            "duration_ms": round((time.time() - started) * 1000, 1),
        })
        return result

    impl.__doc__ = "\n".join(desc_lines)
    impl.__name__ = tool["name"]
    return impl


def build_server():
    catalog = load_catalog()
    client = GatewayClient(GATEWAY, USER, PASSWORD)
    mcp = make_server(
        "zebraops",
        (
            "ZebraOps 运维平台的工具面。所有调用经网关鉴权，等价于当前登录用户的操作；"
            f"写操作{'已开放' if ALLOW_WRITE else '未开放'}，危险操作（destructive）一律不提供。"
        ),
    )

    registered = 0
    for tool in catalog["tools"]:
        impl = make_tool_impl(tool, client)
        if impl is None:
            continue
        mcp.tool(
            name=tool["name"],
            description=f"{tool['description']}。风险上限 {tool['risk_max']}。",
        )(impl)
        registered += 1

    print(f"[zebra-mcp] 已注册 {registered} 个工具，网关 {GATEWAY}，"
          f"写操作={'开' if ALLOW_WRITE else '关'}", file=sys.stderr)
    return mcp


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
