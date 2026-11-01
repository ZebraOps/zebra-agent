"""端到端自测：用裸 JSON-RPC 通过 stdio 驱动 zebra-mcp，验证 wire 协议 + 真实调用。

不走官方 client SDK（v2 的 stdio_client 在 Windows 上会卡在 cwd 设置），
直接用子进程 + JSON-RPC，反而更能说明"这就是一个标准 MCP server"。

用法：
    F:/code/.venv-mcp/Scripts/python.exe mcp_server/smoke_test.py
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
PROTO = "2025-06-18"


def rpc(proc: subprocess.Popen, msg: dict, timeout: float = 30.0) -> dict:
    assert proc.stdin and proc.stdout
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()
    deadline = time.time() + timeout
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("server 关闭了 stdout: " + (proc.stderr.read() if proc.stderr else ""))
        line = line.strip()
        if not line:
            continue
        data = json.loads(line)
        if data.get("id") == msg.get("id"):
            return data
    raise TimeoutError(f"等不到响应: {msg.get('method')}")


def main() -> int:
    env = {**os.environ,
           "ZEBRA_GATEWAY": os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121"),
           "ZEBRA_USER": os.environ.get("ZEBRA_USER", "admin"),
           "ZEBRA_PASSWORD": os.environ.get("ZEBRA_PASSWORD", "admin")}
    proc = subprocess.Popen(
        [sys.executable, str(SERVER)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", bufsize=1, env=env, cwd=str(ROOT),
    )
    try:
        init = rpc(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {"protocolVersion": PROTO,
                                     "capabilities": {},
                                     "clientInfo": {"name": "smoke", "version": "0.1"}}})
        info = init["result"]
        print(f"[1] initialize ok · protocol={info['protocolVersion']} · "
              f"server={info['serverInfo']['name']} {info['serverInfo'].get('version','')}")
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()

        tools = rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        print(f"[2] tools/list → {len(tools)} 个工具")
        print("    " + ", ".join(t["name"] for t in tools[:8]) + " ...")
        sample = next(t for t in tools if t["name"] == "rbac_users")
        print(f"    rbac_users 入参 schema: {json.dumps(sample['inputSchema']['properties'], ensure_ascii=False)[:180]}")

        def call(tool: str, args: dict, rid: int) -> str:
            r = rpc(proc, {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                           "params": {"name": tool, "arguments": args}})
            if "error" in r:
                return f"RPC error: {r['error']}"
            content = r["result"].get("content") or []
            return content[0].get("text", "") if content else json.dumps(r["result"], ensure_ascii=False)

        out = call("rbac_users", {"action": "list", "query": {"page": 1, "page_size": 2}}, 3)
        print("\n[3] rbac_users.list →", out[:220])

        out = call("rbac_users", {"action": "get_roles", "params": {"user_id": 1}}, 4)
        print("\n[4] rbac_users.get_roles(user_id=1) →", out[:160])

        out = call("rbac_users", {"action": "delete_one", "params": {"user_id": 1}}, 5)
        print("\n[5] 写/删动作（应被拒）→", out[:180])

        out = call("rbac_users", {"action": "nope"}, 6)
        print("\n[6] 非法 action →", out[:160])
    finally:
        proc.terminate()

    audit = ROOT / "logs" / "tool_calls.jsonl"
    if audit.exists():
        lines = audit.read_text(encoding="utf-8").strip().splitlines()
        print(f"\n[audit] {len(lines)} 条记录，最后一条：\n        "
              + json.dumps(json.loads(lines[-1]), ensure_ascii=False)[:260])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
