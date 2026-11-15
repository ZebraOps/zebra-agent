"""外部 MCP 服务器的常驻连接池。

为什么不用「每次调用 spawn 一个进程」：
  一次对话可能调十几次工具，每次冷启动 stdio 进程要 0.3~1s，且模型会等；
  外部服务器还可能带连接状态（比如缓存、登录），每次重连等于每次从零开始。

做法：
  - 一个后台线程跑一个自己的 asyncio 事件循环（不干扰 FastAPI 的循环）
  - 每个服务器在循环里开一个常驻会话（stdio / http），保持 context 不退出
  - 同步侧用 run_coroutine_threadsafe + 超时；失败就把会话标死、下次重建
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from typing import Any

CONNECT_TIMEOUT = 20.0
CALL_TIMEOUT = 30.0
TOOLS_TTL = 60.0          # 工具清单缓存：60 秒，避免每次对话都 list_tools


class _Loop:
    """后台事件循环（进程内单例）。"""

    _inst: "_Loop | None" = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, name="mcp-loop", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    @classmethod
    def get(cls) -> "_Loop":
        with cls._lock:
            if cls._inst is None:
                cls._inst = cls()
            return cls._inst


class _Session:
    """一个服务器的常驻会话。"""

    def __init__(self, server: dict) -> None:
        self.server = server
        self.name = server["name"]
        self.session: Any = None
        self.ok = False
        self.error = ""
        self.tools: list[dict] = []
        self.tools_at = 0.0
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Future | None = None

    # ---- 异步侧 ----
    async def _serve(self, ready: asyncio.Future, stop: asyncio.Event) -> None:
        transport = self.server.get("transport", "stdio")
        try:
            if transport == "stdio":
                from mcp import ClientSession, StdioServerParameters
                from mcp.client.stdio import stdio_client
                # Windows 上子进程按控制台代码页（GBK）打中文，父进程按 UTF-8 解码会抛
                # UnicodeDecodeError，把整个 MCP 会话任务弄死（日志里是 future ... exception=ExceptionGroup）。
                # 强制子进程说 UTF-8，并把父进程环境带上——env 传字典是整体替换，不是追加。
                child_env = {**os.environ, **(self.server.get("env") or {})}
                child_env["PYTHONIOENCODING"] = "utf-8"
                child_env["PYTHONUTF8"] = "1"
                params = StdioServerParameters(
                    command=self.server.get("command") or "",
                    args=self.server.get("args") or [],
                    env=child_env,
                )
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as sess:
                        await sess.initialize()
                        ready.set_result(sess)
                        await stop.wait()
            else:
                from mcp import ClientSession
                from mcp.client.streamable_http import streamablehttp_client
                async with streamablehttp_client(self.server.get("url") or "") as (read, write, _):
                    async with ClientSession(read, write) as sess:
                        await sess.initialize()
                        ready.set_result(sess)
                        await stop.wait()
        except Exception as exc:                      # noqa: BLE001
            if not ready.done():
                ready.set_exception(exc)
            raise

    def connect(self) -> None:
        loop = _Loop.get().loop
        ready: asyncio.Future = loop.create_future()
        self._stop = asyncio.Event()
        self._task = loop.create_task(self._serve(ready, self._stop))
        fut = asyncio.run_coroutine_threadsafe(_await_future(ready, CONNECT_TIMEOUT), loop)
        try:
            self.session = fut.result(CONNECT_TIMEOUT + 5)
            self.ok = True
            self.error = ""
        except Exception as exc:                      # noqa: BLE001
            self.ok = False
            self.error = f"{type(exc).__name__}: {exc}"[:300]
            self.close()

    def close(self) -> None:
        loop = _Loop.get().loop
        self.ok = False
        self.session = None
        if self._stop is not None:
            try:
                loop.call_soon_threadsafe(self._stop.set)
            except Exception:                         # noqa: BLE001
                pass
            self._stop = None
        self._task = None

    # ---- 同步侧 ----
    def list_tools(self, force: bool = False) -> list[dict]:
        if self.tools and not force and time.time() - self.tools_at < TOOLS_TTL:
            return self.tools
        if not self.ok:
            self.connect()
        if not self.ok or self.session is None:
            return []
        loop = _Loop.get().loop
        try:
            res = asyncio.run_coroutine_threadsafe(
                asyncio.wait_for(self.session.list_tools(), CALL_TIMEOUT), loop).result(CALL_TIMEOUT + 5)
            self.tools = [{"name": t.name, "description": t.description or "",
                           "input_schema": getattr(t, "inputSchema", None) or {"type": "object", "properties": {}}}
                          for t in res.tools]
            self.tools_at = time.time()
            return self.tools
        except Exception as exc:                      # noqa: BLE001
            self.error = f"list_tools 失败：{type(exc).__name__}: {exc}"[:300]
            self.close()
            return []

    def call(self, tool: str, args: dict | None = None) -> dict:
        if not self.ok:
            self.connect()
        if not self.ok or self.session is None:
            return {"error": "server_unavailable", "server": self.name, "detail": self.error}
        loop = _Loop.get().loop
        try:
            res = asyncio.run_coroutine_threadsafe(
                asyncio.wait_for(self.session.call_tool(tool, args or {}), CALL_TIMEOUT),
                loop).result(CALL_TIMEOUT + 5)
        except Exception as exc:                      # noqa: BLE001
            self.error = f"call 失败：{type(exc).__name__}: {exc}"[:300]
            self.close()
            return {"error": "tool_failed", "server": self.name, "tool": tool, "detail": self.error}

        texts = []
        for item in getattr(res, "content", []) or []:
            text = getattr(item, "text", None)
            if text:
                texts.append(text)
        return {"server": self.name, "tool": tool,
                "is_error": bool(getattr(res, "isError", False)),
                "content": "\n".join(texts)[:6000]}


async def _await_future(fut: asyncio.Future, timeout: float):
    return await asyncio.wait_for(asyncio.shield(fut), timeout)


_POOL: dict[str, _Session] = {}
_POOL_LOCK = threading.Lock()


def session_for(server: dict) -> _Session:
    with _POOL_LOCK:
        key = server["name"]
        cur = _POOL.get(key)
        if cur is None or cur.server.get("command") != server.get("command") \
                or cur.server.get("url") != server.get("url"):
            if cur is not None:
                cur.close()
            cur = _Session(server)
            _POOL[key] = cur
        return cur


def reset() -> None:
    """测试用：关掉所有会话。"""
    with _POOL_LOCK:
        for s in _POOL.values():
            s.close()
        _POOL.clear()


def tool_name(server: str, tool: str) -> str:
    """OpenAI function name 只允许 [a-zA-Z0-9_-]；统一成 mcp_<server>__<tool>。"""
    clean = "".join(c if (c.isalnum() or c in "-_") else "_" for c in f"mcp_{server}__{tool}")
    return clean[:64]


def dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)
