"""小马的长期记忆：跨会话记住「这个人」。

三层设计（刻意分开，不混成一个"记忆"概念）：
1. **会话历史**（已有）：一次对话内的上下文，靠 session_id + agent_message
2. **长期记忆**（本模块）：跨会话的事实/偏好/决定，模型可主动记，人可增删
3. **历史检索**（本模块）：需要时回捞旧对话片段，靠 search_messages

为什么让模型主动记，而不是每轮自动抽取：
自动抽取要多调一次模型（成本 + 延迟 + 可能抽出错的东西），而模型自己决定「这条值得记」
天然带着上下文判断。代价是可能漏记 —— 所以人也能手动加。
"""
from __future__ import annotations

import re

from assistant.model_cli import _conn

MAX_MEMORY_CHARS = 4000        # 注入上限：再多就压历史预算了
MAX_ITEMS = 40


def _row(r) -> dict:
    return {"id": r[0], "kind": r[1], "content": r[2], "source": r[3],
            "hits": r[4], "updated_at": str(r[5])}


def _row_deleted(r) -> dict:
    row = _row(r)
    row["deleted_at"] = str(r[6])
    return row


def add(user_id: str, content: str, *, kind: str = "fact", source: str = "model",
        source_session: int | None = None) -> int:
    content = (content or "").strip()
    if not content:
        raise ValueError("记忆内容不能为空")
    if len(content) > 500:
        raise ValueError("一条记忆最多 500 字，请拆成多条")
    if kind not in ("fact", "preference", "decision", "habit"):
        kind = "fact"
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_memory (user_id, kind, content, source, source_session)
               VALUES (%s,%s,%s,%s,%s)
               ON CONFLICT (user_id, content) DO UPDATE
                 SET kind = EXCLUDED.kind, updated_at = now(), deleted_at = NULL
               RETURNING id""",
            (user_id, kind, content, source, source_session),
        )
        mid = int(cur.fetchone()[0])
    prune(user_id)                     # 每加一条就顺手平衡一次，避免无限增长
    return mid


def prune(user_id: str, keep: int = MAX_ITEMS) -> int:
    """记忆衰减：超过上限时，按「有用程度」淘汰最差的几条。

    打分（越大越该留）：
      hits * 3           —— 真的被反复用到的记忆
      + 10（手动添加）    —— 人写的记忆是刻意维护的，别让模型记的东西把它挤掉
      - 年龄天数 * 0.5    —— 越旧越可能过期（集群 id、临时环境这类）

    为什么淘汰而不是全留：注入预算只有 4000 字符，留一堆过期事实等于把新信息挤掉。
    淘汰是**软删除**（deleted_at），随时能恢复，不是物理清除。
    """
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """WITH scored AS (
                 SELECT id, (hits * 3
                             + CASE WHEN source = 'page' THEN 10 ELSE 0 END
                             - EXTRACT(EPOCH FROM (now() - updated_at)) / 86400.0 * 0.5) AS score
                 FROM agent_memory WHERE user_id = %s AND deleted_at IS NULL
               )
               UPDATE agent_memory SET deleted_at = now()
               WHERE id IN (SELECT id FROM scored ORDER BY score ASC
                            LIMIT GREATEST((SELECT count(*) FROM scored) - %s, 0))""",
            (user_id, int(keep)),
        )
        return cur.rowcount


def list_for(user_id: str, limit: int = MAX_ITEMS, offset: int = 0) -> list[dict]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id, kind, content, source, hits, updated_at FROM agent_memory
               WHERE user_id = %s AND deleted_at IS NULL
               ORDER BY updated_at DESC LIMIT %s OFFSET %s""",
            (user_id, limit, offset),
        )
        return [_row(r) for r in cur.fetchall()]


def count_for(user_id: str) -> int:
    """未归档记忆总数（列表分页用）。"""
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM agent_memory WHERE user_id = %s AND deleted_at IS NULL",
                    (user_id,))
        return int(cur.fetchone()[0])


def delete(user_id: str, memory_id: int) -> None:
    """软删除：只是不再注入，内容仍留在库里，可以恢复。"""
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE agent_memory SET deleted_at = now()
               WHERE id = %s AND user_id = %s AND deleted_at IS NULL""",
            (memory_id, user_id))
        if cur.rowcount == 0:
            raise KeyError(memory_id)


def restore(user_id: str, memory_id: int) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE agent_memory SET deleted_at = NULL, updated_at = now()
               WHERE id = %s AND user_id = %s""",
            (memory_id, user_id))
        if cur.rowcount == 0:
            raise KeyError(memory_id)


def list_archived(user_id: str, limit: int = 100, offset: int = 0) -> list[dict]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id, kind, content, source, hits, updated_at, deleted_at
               FROM agent_memory
               WHERE user_id = %s AND deleted_at IS NOT NULL
               ORDER BY deleted_at DESC LIMIT %s OFFSET %s""",
            (user_id, limit, offset))
        return [_row_deleted(r) for r in cur.fetchall()]


def count_archived(user_id: str) -> int:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM agent_memory WHERE user_id = %s AND deleted_at IS NOT NULL",
                    (user_id,))
        return int(cur.fetchone()[0])


def clear(user_id: str) -> int:
    """把全部记忆归档（软删），不是物理清除。"""
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE agent_memory SET deleted_at = now()
               WHERE user_id = %s AND deleted_at IS NULL""", (user_id,))
        return cur.rowcount


def bump_hits(user_id: str, ids: list[int]) -> None:
    if not ids:
        return
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE agent_memory SET hits = hits + 1 WHERE user_id = %s AND id = ANY(%s)",
                    (user_id, ids))


def prompt_block(user_id: str) -> tuple[str, list[int]]:
    """给 system prompt 用的记忆块（按预算截断）。返回 (文本, 用了哪些 id)。"""
    items = list_for(user_id)
    if not items:
        return "", []
    label = {"fact": "事实", "preference": "偏好", "decision": "决定", "habit": "习惯"}
    lines, used, total = [], [], 0
    for it in items:
        line = f"- [{label.get(it['kind'], it['kind'])}] {it['content']}"
        if total + len(line) > MAX_MEMORY_CHARS:
            break
        lines.append(line)
        used.append(it["id"])
        total += len(line)
    if not lines:
        return "", []
    text = ("关于当前用户的记忆（跨会话保留，可能是旧信息；与本次事实冲突时以实测为准）：" + chr(10)
            + chr(10).join(lines))
    return text, used


def search_messages(user_id: str, keyword: str, limit: int = 8) -> list[dict]:
    """在**这个人的历史会话**里搜关键词，返回带会话标题的片段。"""
    kw = (keyword or "").strip()
    if len(kw) < 2:
        return []
    like = f"%{kw}%"
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT m.session_id, s.title, m.role, m.content, m.created_at
               FROM agent_message m JOIN agent_session s ON s.id = m.session_id
               WHERE s.user_id = %s AND m.content ILIKE %s
               ORDER BY m.id DESC LIMIT %s""",
            (user_id, like, limit),
        )
        rows = cur.fetchall()
    out = []
    for sid, title, role, content, created in rows:
        snippet = re.sub(r"\s+", " ", content or "")[:220]
        out.append({"session_id": sid, "title": title, "role": role,
                    "snippet": snippet, "created_at": str(created)})
    return out
