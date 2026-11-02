"""控制面工具（incident / 审批）—— 让 agent 能开事件、推状态、看审批队列。

与业务工具的区别：
- 业务工具走网关（ZebraGateway → RBAC/CICD/RAG），受 RBAC 权限点约束
- 控制面工具走控制面 API（:4125），**复用同一套 JWT**，权限点前缀 agent:

打标：所有由 agent 创建的对象都带 `origin='agent'`（请求头 X-Origin: agent），
页面上一眼能看出"这是机器开的单"还是"人开的"。

边界：**不提供"批准/驳回"工具**。审批必须由人完成，否则等于自审自批。
"""
from __future__ import annotations

import json
import os
from typing import Any

import httpx

CONTROL_API = os.environ.get("ZEBRA_CONTROL_API", "http://127.0.0.1:4125")


class ControlClient:
    def __init__(self, token_provider, base: str = CONTROL_API):
        self.base = base.rstrip("/")
        self._token = token_provider          # callable -> JWT
        self._http = httpx.Client(timeout=20)

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._token()}", "X-Origin": "agent",
                "Content-Type": "application/json"}

    def get(self, path: str) -> dict:
        r = self._http.get(f"{self.base}{path}", headers=self._headers())
        return {"http_status": r.status_code, "body": _body(r)}

    def post(self, path: str, payload: dict) -> dict:
        r = self._http.post(f"{self.base}{path}", headers=self._headers(),
                            content=json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        return {"http_status": r.status_code, "body": _body(r)}


def _body(r: httpx.Response) -> Any:
    try:
        return r.json()
    except Exception:                                  # noqa: BLE001
        return {"raw": r.text[:1000]}


def register_control_tools(mcp, token_provider) -> int:
    """把控制面工具注册到 MCP server，返回注册数量。"""
    c = ControlClient(token_provider)

    @mcp.tool(name="incident_list",
              description="列出运维事件（state=open/all 或具体状态）。事件是状态机对象。")
    def incident_list(state: str = "open") -> dict:
        return c.get(f"/api/incidents?state={state}")

    @mcp.tool(name="incident_open",
              description="开一个运维事件（observe 状态）。症状必须写清楚：看到了什么、影响面多大。")
    def incident_open(title: str, symptom: str, severity: str = "medium") -> dict:
        return c.post("/api/incidents", {"title": title, "symptom": symptom,
                                        "severity": severity, "actor": "agent:zebra-mcp"})

    @mcp.tool(name="incident_advance",
              description=("推进事件状态。合法迁移：observe→hypothesize→plan→awaiting_approval"
                           "→acting→verifying→closed，任意状态可→aborted，verifying 可退回 plan。"
                           "必填字段：hypothesize 需 hypothesis，plan 需 plan，"
                           "awaiting_approval 需 approval_id，acting 需 tool_call_ids，verifying 需 verify_result。"))
    def incident_advance(incident_id: int, to_state: str, note: str = "",
                         hypothesis: str | None = None, plan: Any = None,
                         approval_id: int | None = None,
                         tool_call_ids: list[int] | None = None,
                         verify_result: Any = None) -> dict:
        payload = {"to_state": to_state, "actor": "agent:zebra-mcp", "note": note,
                   "hypothesis": hypothesis, "plan": plan, "approval_id": approval_id,
                   "tool_call_ids": tool_call_ids, "verify_result": verify_result}
        return c.post(f"/api/incidents/{incident_id}/advance", payload)

    @mcp.tool(name="approval_list",
              description="查看写操作审批队列（只读）。审批由人完成，agent 不能自己批准。")
    def approval_list(status: str = "pending") -> dict:
        return c.get(f"/api/approvals?status={status}")

    return 4
