"""工具调用频次统计：决定下一轮预装哪些工具。

为什么要它：工具面按需加载后，高频工具每次都要 `load_tools` 一次往返（约 2.7k prompt + 一秒）。
按「这个人最近实际调过什么」预装 2-3 个，绝大多数会话就零额外往返。

口径与取舍：
- 按 **actor（用户 sub）+ 工具名** 记总数与最近一次时间，不存每次调用的流水
  （`agent_tool_call` 已有全量流水，这里是给「预装」用的轻量汇总量）；
- 只统计真正执行到的工具（`load_tools` 之类的元工具不入表，否则会把自己推成热工具）；
- 表不存在时自动建（`ensure_table`），老库升级不用手工迁移。
"""
from __future__ import annotations

import logging

from assistant.model_cli import _conn

log = logging.getLogger(__name__)

_TABLE_READY = False


def ensure_table() -> None:
    global _TABLE_READY
    if _TABLE_READY:
        return
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """CREATE TABLE IF NOT EXISTS agent_tool_stat (
                   actor      text        NOT NULL,
                   tool       text        NOT NULL,
                   calls      bigint      NOT NULL DEFAULT 0,
                   last_at    timestamptz NOT NULL DEFAULT now(),
                   PRIMARY KEY (actor, tool)
               )"""
        )
    _TABLE_READY = True


def bump(actor: str, tool: str) -> None:
    """记一次工具调用。统计失败绝不影响对话本身。"""
    if not actor or not tool:
        return
    try:
        ensure_table()
        with _conn() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO agent_tool_stat (actor, tool, calls, last_at)
                   VALUES (%s, %s, 1, now())
                   ON CONFLICT (actor, tool)
                   DO UPDATE SET calls = agent_tool_stat.calls + 1, last_at = now()""",
                (actor, tool),
            )
    except Exception:                                  # noqa: BLE001 - 统计是旁路
        log.warning("工具频次写入失败 tool=%s", tool, exc_info=True)


def top_tools(actor: str, limit: int = 3, days: int = 30) -> list[str]:
    """该用户最近 N 天调用最多的工具名，按次数降序。"""
    if not actor:
        return []
    try:
        ensure_table()
        with _conn() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT tool FROM agent_tool_stat
                   WHERE actor = %s AND last_at > now() - (%s || ' days')::interval
                   ORDER BY calls DESC, last_at DESC LIMIT %s""",
                (actor, int(days), int(limit)),
            )
            return [r[0] for r in cur.fetchall()]
    except Exception:                                  # noqa: BLE001 - 读不到就不预装
        log.warning("工具频次读取失败 actor=%s", actor, exc_info=True)
        return []


def summary(actor: str, limit: int = 10) -> list[dict]:
    """给前端/接口看的明细：工具、次数、最近一次。"""
    try:
        ensure_table()
        with _conn() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT tool, calls, last_at FROM agent_tool_stat
                   WHERE actor = %s ORDER BY calls DESC, last_at DESC LIMIT %s""",
                (actor, int(limit)),
            )
            return [{"tool": t, "calls": int(c), "last_at": str(a)} for t, c, a in cur.fetchall()]
    except Exception:                                  # noqa: BLE001
        return []
