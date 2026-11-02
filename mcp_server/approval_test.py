"""写操作审批链路测试：dry-run → 建审批单 → 人工批准 → 执行 → 审计落库。

选的动作是 gateway_admin.reload（POST /admin/routes/reload），
它幂等、无副作用、不传 body，最适合验证"写"链路本身。

用法：
    F:/code/.venv-mcp/Scripts/python.exe mcp_server/approval_test.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "mcp_server" / "zebra_mcp" / "server.py"
PY = sys.executable
PROTO = "2025-06-18"


def rpc(proc, msg, timeout=40.0):
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()
    deadline = time.time() + timeout
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("server 退出: " + (proc.stderr.read() or ""))
        line = line.strip()
        if not line:
            continue
        data = json.loads(line)
        if data.get("id") == msg.get("id"):
            return data
    raise TimeoutError(msg.get("method"))


def start_server(extra_env: dict) -> subprocess.Popen:
    env = {**os.environ, "ZEBRA_GATEWAY": "http://127.0.0.1:4121",
           "ZEBRA_USER": "admin", "ZEBRA_PASSWORD": "admin", **extra_env}
    proc = subprocess.Popen([PY, str(SERVER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1,
                            env=env, cwd=str(ROOT))
    rpc(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
               "params": {"protocolVersion": PROTO, "capabilities": {},
                          "clientInfo": {"name": "approval-test", "version": "0.1"}}})
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    proc.stdin.flush()
    return proc


def call(proc, tool: str, args: dict, rid: int) -> str:
    r = rpc(proc, {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                   "params": {"name": tool, "arguments": args}})
    content = r.get("result", {}).get("content") or []
    return content[0].get("text", "") if content else json.dumps(r, ensure_ascii=False)


def psql(sql: str) -> str:
    out = subprocess.run(
        ["docker", "exec", "zebra-pg", "psql", "-U", "zebra", "-d", "zebra_cicd", "-Atc", sql],
        capture_output=True, text=True, encoding="utf-8")
    return (out.stdout or out.stderr).strip()


def main() -> int:
    print("=== 阶段 1：只读 server（写操作未注册）===")
    proc = start_server({"ZEBRA_ALLOW_WRITE": "0"})
    try:
        out = call(proc, "gateway_admin", {"action": "list_routes"}, 2)
        print("list_routes →", out[:120].replace("\n", " "))
        out = call(proc, "gateway_admin", {"action": "reload"}, 3)
        print("reload（应不存在）→", out[:140].replace("\n", " "))
    finally:
        proc.terminate()

    print("\n=== 阶段 2：写操作开启，走审批 ===")
    proc = start_server({"ZEBRA_ALLOW_WRITE": "1"})
    try:
        out = call(proc, "gateway_admin", {"action": "reload", "dry_run": True}, 10)
        print("[dry-run] →", out.replace("\n", " ")[:200])

        out = call(proc, "gateway_admin", {"action": "reload"}, 11)
        print("[建审批] →", out.replace("\n", " ")[:220])
        aid = json.loads(out).get("approval_id")
        if not aid:
            print("!! 没拿到 approval_id，终止")
            return 1

        print("\n[待审批队列]")
        print(psql("select id,status,tool,action from agent_approval order by id desc limit 3;"))

        print("\n[人工批准]")
        r = subprocess.run([PY, "-m", "zebra_mcp.approval_cli", "approve", str(aid), "--by", "陈文明"],
                           cwd=str(ROOT / "mcp_server"), capture_output=True, text=True,
                           encoding="utf-8", env={**os.environ, "PYTHONPATH": str(ROOT / "mcp_server")})
        print(r.stdout.strip() or r.stderr.strip())

        out = call(proc, "gateway_admin", {"action": "reload", "approval_id": aid}, 12)
        print("\n[执行] →", out.replace("\n", " ")[:200])

        out = call(proc, "gateway_admin", {"action": "reload", "approval_id": aid}, 13)
        print("[重复用同一审批] →", out.replace("\n", " ")[:160])
    finally:
        proc.terminate()

    print("\n=== 数据库核对 ===")
    print("approval:", psql("select id,status,decided_by,executed_at is not null from agent_approval order by id desc limit 2;"))
    print("tool_call:", psql("select id,tool,risk,coalesce(approved_by,'-'),coalesce(verify_status,'(null)'),approval_id "
                             "from agent_tool_call order by id desc limit 4;"))
    print("未验证写操作视图:", psql("select count(*) from v_unverified_writes;"))
    print("trace:", psql("select trace_id,status,agent_identity from agent_trace order by started_at desc limit 2;"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
