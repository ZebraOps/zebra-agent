"""会话持久化：一个会话 = 一条 agent_session + 多条 agent_message。"""
from __future__ import annotations

import json

from assistant.model_cli import _conn


def create(user_id: str, page_ctx: dict | None = None, title: str = "", model: str = "") -> int:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO agent_session (user_id, title, page_ctx, model) VALUES (%s,%s,%s,%s) RETURNING id",
            (user_id, title[:200], json.dumps(page_ctx or {}, ensure_ascii=False), model),
        )
        return int(cur.fetchone()[0])


def append(session_id: int, role: str, content: str = "", tool_calls=None, tokens: int = 0,
           usage: dict | None = None) -> None:
    """usage 是这一轮的模型用量（prompt/completion/cost/calls/latency）。

    单存 tokens 只有总数，界面上就只剩「本次回答 N tokens」；把明细一起存下来，
    刷新页面、翻历史都能看到 ↑输入 ↓输出 和费用。
    """
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_message (session_id, role, content, tool_calls, tokens, usage)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (session_id, role, content, json.dumps(tool_calls, ensure_ascii=False) if tool_calls else None,
             tokens, json.dumps(usage, ensure_ascii=False) if usage else None),
        )


def owner_of(session_id: int) -> str | None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT user_id FROM agent_session WHERE id = %s", (session_id,))
        row = cur.fetchone()
        return row[0] if row else None


def history(session_id: int, limit: int = 16) -> list[dict]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT role, content FROM (
                 SELECT id, role, content FROM agent_message
                 WHERE session_id = %s AND role IN ('user','assistant') AND content <> ''
                 ORDER BY id DESC LIMIT %s
               ) t ORDER BY id""",
            (session_id, limit),
        )
        return [{"role": r, "content": c} for r, c in cur.fetchall()]


def list_sessions(user_id: str, limit: int = 20, offset: int = 0) -> list[dict]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT s.id, s.created_at, s.title, s.model,
                      (SELECT count(*) FROM agent_message m WHERE m.session_id = s.id) AS msg_count
               FROM agent_session s
               WHERE s.user_id = %s ORDER BY s.id DESC LIMIT %s OFFSET %s""",
            (user_id, limit, offset),
        )
        return [{"id": i, "created_at": str(t), "title": ti, "model": m, "message_count": n}
                for i, t, ti, m, n in cur.fetchall()]


def messages(session_id: int, limit: int = 30, before_id: int | None = None) -> list[dict]:
    """取**最新**的 limit 条（不是最早的），可带 before_id 往前翻。

    原实现 ORDER BY id LIMIT N 取的是最早 N 条：几百条消息的会话，
    用户打开只能看到开头，最近的对话反而看不到。
    """
    sql = ("SELECT id, created_at, role, content, tokens, usage "
           "FROM agent_message WHERE session_id = %s")
    args: list = [session_id]
    if before_id is not None:
        sql += " AND id < %s"
        args.append(before_id)
    sql += " ORDER BY id DESC LIMIT %s"
    args.append(limit)
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(sql, tuple(args))
        rows = cur.fetchall()
    rows.reverse()   # 倒序取、正序还，界面都是从旧到新
    return [{"id": i, "created_at": str(t), "role": r, "content": c, "tokens": tk,
             "usage": u if isinstance(u, dict) else None}
            for i, t, r, c, tk, u in rows]


def count_messages(session_id: int, before_id: int | None = None) -> int:
    sql = "SELECT count(*) FROM agent_message WHERE session_id = %s"
    args: list = [session_id]
    if before_id is not None:
        sql += " AND id < %s"
        args.append(before_id)
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(sql, tuple(args))
        return int(cur.fetchone()[0])


def title_of(session_id: int) -> str:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT title FROM agent_session WHERE id = %s", (session_id,))
        row = cur.fetchone()
        return (row[0] or "") if row else ""


def touch_title(session_id: int, title: str) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE agent_session SET title = %s WHERE id = %s AND title = ''", (title[:80], session_id))


def record_llm_call(record: dict, trace_id: str, session_id: int | None) -> None:
    from assistant.billing import ensure_billing_schema
    ensure_billing_schema()
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_llm_call
                 (trace_id, session_id, model, prompt_tokens, completion_tokens,
                  cache_hit_tokens, cache_miss_tokens, cost, latency_ms, status, error, fallback_from)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (trace_id, session_id, record.get("model", ""), record.get("prompt_tokens", 0),
             record.get("completion_tokens", 0), record.get("cache_hit_tokens", 0),
             record.get("cache_miss_tokens", 0), record.get("cost", 0), record.get("latency_ms", 0),
             record.get("status", "ok"), record.get("error"), record.get("fallback_from")),
        )


def count_sessions(user_id: str) -> int:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM agent_session WHERE user_id = %s", (user_id,))
        return int(cur.fetchone()[0])
