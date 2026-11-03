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


def append(session_id: int, role: str, content: str = "", tool_calls=None, tokens: int = 0) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO agent_message (session_id, role, content, tool_calls, tokens) VALUES (%s,%s,%s,%s,%s)",
            (session_id, role, content, json.dumps(tool_calls, ensure_ascii=False) if tool_calls else None, tokens),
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


def messages(session_id: int, limit: int = 100) -> list[dict]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, created_at, role, content, tokens FROM agent_message WHERE session_id = %s ORDER BY id LIMIT %s",
            (session_id, limit),
        )
        return [{"id": i, "created_at": str(t), "role": r, "content": c, "tokens": tk}
                for i, t, r, c, tk in cur.fetchall()]


def title_of(session_id: int) -> str:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT title FROM agent_session WHERE id = %s", (session_id,))
        row = cur.fetchone()
        return (row[0] or "") if row else ""


def touch_title(session_id: int, title: str) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE agent_session SET title = %s WHERE id = %s AND title = ''", (title[:80], session_id))


def record_llm_call(record: dict, trace_id: str, session_id: int | None) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_llm_call
                 (trace_id, session_id, model, prompt_tokens, completion_tokens,
                  cache_hit_tokens, cache_miss_tokens, cost, latency_ms, status, error)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (trace_id, session_id, record.get("model", ""), record.get("prompt_tokens", 0),
             record.get("completion_tokens", 0), record.get("cache_hit_tokens", 0),
             record.get("cache_miss_tokens", 0), record.get("cost", 0), record.get("latency_ms", 0),
             record.get("status", "ok"), record.get("error")),
        )


def count_sessions(user_id: str) -> int:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM agent_session WHERE user_id = %s", (user_id,))
        return int(cur.fetchone()[0])
