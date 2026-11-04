"""验证 rag_query 工具：起 MCP server（stdio），列工具，调用一次，打印结果。

用法：F:/code/.venv-mcp/Scripts/python.exe mcp_server/rag_tool_check.py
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


def rpc(proc: subprocess.Popen, msg: dict, timeout: float = 120.0) -> dict:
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
    raise TimeoutError(msg.get("method"))


def main() -> int:
    env = {**os.environ, "ZEBRA_GATEWAY": "http://127.0.0.1:4121",
           "ZEBRA_USER": os.environ.get("ZEBRA_USER", "admin")}
    proc = subprocess.Popen([sys.executable, str(SERVER)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", bufsize=1, env=env, cwd=str(ROOT))
    try:
        rpc(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": PROTO, "capabilities": {},
                              "clientInfo": {"name": "rag-check", "version": "0.1"}}})
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()

        tools = rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        names = [t["name"] for t in tools]
        print(f"工具总数 {len(names)}，其中 rag_query 在列: {'rag_query' in names}")

        res = rpc(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                         "params": {"name": "rag_query",
                                    "arguments": {"question": "重启服务的步骤是什么", "top_k": 3}}})
        payload = res.get("result", {}).get("content") or res.get("error")
        text = payload[0].get("text") if isinstance(payload, list) else json.dumps(payload, ensure_ascii=False)
        print("工具返回:", text[:600])
        return 0
    finally:
        proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
