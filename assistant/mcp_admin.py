"""MCP 服务器注册表：登记外部 MCP 服务器、探测它们的工具、启停。

只做「管理与探测」。把外部服务器的工具真正接进小马的运行时是下一步（N2-3）：
每次对话临时 spawn 一个进程太慢，需要常驻会话 + 健康检查，单独一期做。
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from assistant.model_cli import _conn

PROBE_TIMEOUT = 20.0


def list_servers() -> list[dict]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT id, name, transport, command, args, url, enabled, descr,
                              last_status, last_error, last_probe_at, tools, read_only
                       FROM agent_mcp_server ORDER BY name""")
        rows = cur.fetchall()
    out = []
    for (sid, name, transport, command, args, url, enabled, descr,
         last_status, last_error, last_probe_at, tools, read_only) in rows:
        t = json.loads(tools) if isinstance(tools, str) else (tools or [])
        out.append({"id": sid, "name": name, "transport": transport, "command": command or "",
                    "args": json.loads(args) if isinstance(args, str) else (args or []),
                    "url": url or "", "enabled": enabled, "desc": descr or "",
                    "last_status": last_status or "unknown", "last_error": last_error or "",
                    "last_probe_at": str(last_probe_at) if last_probe_at else "",
                    "tools": t, "tool_count": len(t),
                    "read_only": True if read_only is None else read_only})
    return out


def add_server(*, name: str, transport: str, desc: str = "", command: str = "",
               args: list[str] | None = None, url: str = "", env: dict | None = None) -> int:
    if transport not in ("stdio", "http"):
        raise ValueError("transport 只能是 stdio 或 http")
    if transport == "stdio" and not command:
        raise ValueError("stdio 传输必须填启动命令")
    if transport == "http" and not url.startswith(("http://", "https://")):
        raise ValueError("http 传输必须填 http(s) 地址")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_mcp_server (name, transport, command, args, url, env, descr)
               VALUES (%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (name) DO UPDATE
                 SET transport=EXCLUDED.transport, command=EXCLUDED.command, args=EXCLUDED.args,
                     url=EXCLUDED.url, env=EXCLUDED.env, descr=EXCLUDED.descr
               RETURNING id""",
            (name, transport, command, json.dumps(args or []), url,
             json.dumps(env or {}), desc),
        )
        return int(cur.fetchone()[0])


def set_read_only(server_id: int, read_only: bool) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE agent_mcp_server SET read_only=%s WHERE id=%s", (read_only, server_id))
        if cur.rowcount == 0:
            raise KeyError(server_id)


def enabled_servers(allow_write: bool = False) -> list[dict]:
    """给小马用的服务器：启用 + （只读 或 本次允许写）。"""
    return [s for s in list_servers()
            if s["enabled"] and (s["read_only"] or allow_write)]


def set_enabled(server_id: int, enabled: bool) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE agent_mcp_server SET enabled=%s WHERE id=%s", (enabled, server_id))
        if cur.rowcount == 0:
            raise KeyError(server_id)


def delete_server(server_id: int) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM agent_mcp_server WHERE id=%s", (server_id,))
        if cur.rowcount == 0:
            raise KeyError(server_id)


def _save_probe(server_id: int, status: str, tools: list[str] | None = None,
                error: str = "") -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE agent_mcp_server
               SET last_status=%s, last_error=%s, last_probe_at=now(),
                   tools=coalesce(%s, tools)
               WHERE id=%s""",
            (status, error[:500], json.dumps(tools) if tools is not None else None, server_id),
        )


async def _list_tools_stdio(command: str, args: list[str], env: dict | None) -> list[str]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=command, args=args, env=env or None)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            res = await session.list_tools()
            return [t.name for t in res.tools]


async def _list_tools_http(url: str) -> list[str]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            res = await session.list_tools()
            return [t.name for t in res.tools]


def probe(server_id: int) -> dict:
    """真连一次，把工具名抓回来。失败也记录，不抛。"""
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT name, transport, command, args, url, env
                       FROM agent_mcp_server WHERE id=%s""", (server_id,))
        row = cur.fetchone()
    if not row:
        raise KeyError(server_id)
    name, transport, command, args, url, env = row
    args = json.loads(args) if isinstance(args, str) else (args or [])
    env = json.loads(env) if isinstance(env, str) else (env or {})

    try:
        if transport == "stdio":
            tools = asyncio.run(asyncio.wait_for(_list_tools_stdio(command, args, env), PROBE_TIMEOUT))
        else:
            tools = asyncio.run(asyncio.wait_for(_list_tools_http(url), PROBE_TIMEOUT))
    except Exception as exc:                             # noqa: BLE001
        msg = f"{type(exc).__name__}: {exc}"
        _save_probe(server_id, "error", None, msg)
        return {"ok": False, "error": msg[:300], "tools": []}

    _save_probe(server_id, "ok", tools, "")
    return {"ok": True, "tools": tools, "count": len(tools)}


def seed_builtin() -> int:
    """把平台自己的 zebra_mcp 登记成一条示例（stdio，当前 venv 解释器）。"""
    import sys

    server_path = str((__import__("pathlib").Path(__file__).resolve().parents[1]
                       / "mcp_server" / "zebra_mcp" / "server.py"))
    return add_server(name="zebraops-native", transport="stdio",
                      command=sys.executable, args=[server_path],
                      desc="平台自带的 MCP 工具面（24 业务工具 + 4 控制面工具），只读")
