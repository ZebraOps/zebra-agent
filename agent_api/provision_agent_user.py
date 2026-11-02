"""建一个专用的 agent-mcp RBAC 用户（最小权限），并做权限负向测试。

产物：
- 功能点 agent:read / agent:incident:write（不建 agent:approval:decide —— 审批必须人做）
- 角色 agent-mcp
- 用户 agent-mcp（密码随机生成，写入 deploy/.env 的 ZEBRA_AGENT_PASSWORD，不回显）

用法：
    F:/code/.venv-mcp/Scripts/python.exe agent_api/provision_agent_user.py
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GW = "http://127.0.0.1:4121"
CONTROL = "http://127.0.0.1:4125"


def call(method: str, url: str, body=None, token: str | None = None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except Exception:                                    # noqa: BLE001
            return e.code, {"raw": raw[:300]}


def login(u: str, p: str) -> str:
    st, body = call("POST", f"{GW}/rbac/login/access-token", {"username": u, "password": p})
    if st != 200:
        raise SystemExit(f"登录 {u} 失败：{st} {body}")
    return body["data"]["token"]


def main() -> int:
    admin = login("admin", "admin")

    # 1) 功能点
    func_ids = {}
    for name in ("agent:read", "agent:incident:write"):
        st, body = call("POST", f"{GW}/rbac/functions", {
            # uri+method 组合必须唯一，否则 RBAC 报"URI和请求方法组合已存在"
            "func_name": name, "uri": "/__" + name.replace(":", "_"), "method_type": "*",
            "status": "0", "group_id": 1,
        }, admin)
        if st == 200:
            func_ids[name] = body["data"]["func_id"]
            print(f"  + 功能点 {name} → id={func_ids[name]}")
        else:
            # 已存在则查出来
            st2, lb = call("GET", f"{GW}/rbac/functions?name={name}", token=admin)
            recs = (lb.get("data") or {}).get("records") or []
            if recs:
                func_ids[name] = recs[0]["func_id"]
                print(f"  = 功能点 {name} 已存在 → id={func_ids[name]}")
            else:
                print(f"  ! 功能点 {name} 创建失败：{st} {body}")
                return 1

    # 2) 角色
    st, body = call("POST", f"{GW}/rbac/roles", {
        "role_name": "agent-mcp", "role_desc": "MCP agent 专用：只能看事件与开/推事件，不能审批",
        "status": "0", "group_id": 1,
    }, admin)
    role_id = body.get("data", {}).get("role_id") if st == 200 else None
    if not role_id:
        st2, lb = call("GET", f"{GW}/rbac/roles?role_name=agent-mcp", token=admin)
        recs = (lb.get("data") or {}).get("records") or []
        role_id = recs[0]["role_id"] if recs else None
    if not role_id:
        print("角色创建失败:", st, body)
        return 1
    print(f"  角色 agent-mcp → id={role_id}")

    # 3) 绑定功能点
    st, body = call("POST", f"{GW}/rbac/roles/{role_id}/functions",
                    list(func_ids.values()), admin)
    print(f"  绑定功能点 → {st}")

    # 4) 用户（密码随机，写 .env，不回显）
    password = secrets.token_urlsafe(24)
    st, body = call("POST", f"{GW}/rbac/users", {
        "username": "agent-mcp", "nickname": "MCP Agent", "email": "agent-mcp@example.com",
        "password": password, "superuser": "10", "status": "0", "role_ids": [role_id],
    }, admin)
    if st != 200:
        print("用户创建失败:", st, body)
        return 1
    print(f"  用户 agent-mcp → id={body['data'].get('user_id')}")

    env = ROOT / "deploy" / ".env"
    text = env.read_text(encoding="utf-8") if env.exists() else ""
    if "ZEBRA_AGENT_PASSWORD=" not in text:
        env.write_text(text.rstrip("\n") + f"\n# agent-mcp 专用账号（最小权限）\nZEBRA_AGENT_PASSWORD={password}\n",
                       encoding="utf-8")
    print("  密码已写入 deploy/.env（不回显）")

    # 5) 权限测试
    print("\n== 权限测试（用 agent-mcp 自己的 token）==")
    tok = login("agent-mcp", password)
    st, _ = call("GET", f"{CONTROL}/api/incidents", token=tok)
    print(f"  读事件           → {st}  {'✓ 允许' if st == 200 else '✗ 应允许'}")
    st, body = call("POST", f"{CONTROL}/api/incidents",
                    {"title": "agent-mcp 权限验证", "symptom": "验证最小权限角色", "severity": "low",
                     "actor": "agent:agent-mcp"}, tok)
    print(f"  开事件           → {st}  {'✓ 允许' if st == 200 else '✗ 应允许'}  {body.get('id', '')}")
    st, body = call("POST", f"{CONTROL}/api/approvals/1/decide", {"approve": True, "by": "agent-mcp"}, tok)
    print(f"  审批写操作       → {st}  {body.get('detail')}  {'✓ 被拒（正确）' if st == 403 else '✗ 不该允许'}")
    st, _ = call("POST", f"{GW}/cicd/api/k8s/clusters", {"name": "x"}, tok)
    print(f"  越权建 k8s 集群  → {st}  {'✓ 被拒' if st in (401, 403) else '? 需确认'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
