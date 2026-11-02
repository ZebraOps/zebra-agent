"""回滚链路测试：改 admin 的 nickname → 审批 → 执行 → 回滚 → 校验恢复。

这个测试真的会改数据，但结尾会回滚回原值，并核对数据库里的 rollback_of 关联。

用法：
    F:/code/.venv-mcp/Scripts/python.exe mcp_server/rollback_test.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp_server" / "zebra_mcp"))
os.environ["ZEBRA_ALLOW_WRITE"] = "1"

import server  # noqa: E402

PY = sys.executable
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "mcp_server")}


def psql(sql: str) -> str:
    out = subprocess.run(["docker", "exec", "zebra-pg", "psql", "-U", "zebra", "-d", "zebra_cicd", "-Atc", sql],
                         capture_output=True, text=True, encoding="utf-8")
    return (out.stdout or out.stderr).strip()


def main() -> int:
    assert server.ALLOW_WRITE
    client = server.GatewayClient(server.GATEWAY, "admin", "admin")
    store = server.Store(server.AUDIT_LOG, actor="rollback-test")
    catalog = server.load_catalog()
    registry = {t["name"]: {a["id"]: a for a in t["actions"]} for t in catalog["tools"]}
    rules = server.load_verify_rules()
    tool = next(t for t in catalog["tools"] if t["name"] == "rbac_users")
    impl = server.make_tool_impl(tool, client, store, registry, rules)

    cur = client.call("GET", "/rbac/users/1", params={}, query={}, body=None)["body"]["data"]
    original = cur["nickname"]
    print(f"原 nickname = {original!r}")

    body = {k: cur[k] for k in ("username", "nickname", "email", "tel", "status", "superuser") if k in cur}
    body["nickname"] = original + "-rollback-test"

    r1 = impl("update_one", params={"user_id": 1}, body=body)
    aid = r1.get("approval_id")
    print(f"① 建审批 approval_id={aid}（含 pre_state？{psql(f'select pre_state is not null from agent_approval where id={aid};')}）")
    subprocess.run([PY, "-m", "zebra_mcp.approval_cli", "approve", str(aid), "--by", "陈文明"],
                   cwd=str(ROOT / "mcp_server"), capture_output=True, text=True, env=ENV)

    r2 = impl("update_one", params={"user_id": 1}, body=body, approval_id=aid)
    now = client.call("GET", "/rbac/users/1", params={}, query={}, body=None)["body"]["data"]["nickname"]
    print(f"② 执行 → http={r2['http_status']} verify={r2.get('_verify', {}).get('status')} 当前 nickname={now!r}")

    r3 = subprocess.run([PY, "-m", "zebra_mcp.rollback_cli", str(aid), "--by", "陈文明"],
                        cwd=str(ROOT / "mcp_server"), capture_output=True, text=True, env=ENV)
    print("③ 回滚 →", (r3.stdout or r3.stderr).strip()[:220].replace("\n", " "))

    back = client.call("GET", "/rbac/users/1", params={}, query={}, body=None)["body"]["data"]["nickname"]
    print(f"④ 回滚后 nickname = {back!r}  {'✓ 已恢复' if back == original else '✗ 未恢复'}")

    print("\n=== 数据库 ===")
    print("tool_call:", psql("select id,tool,risk,coalesce(approved_by,'-'),coalesce(verify_status,'-'),"
                             "coalesce(rollback_of::text,'-') from agent_tool_call order by id desc limit 3;"))
    return 0 if back == original else 1


if __name__ == "__main__":
    raise SystemExit(main())
