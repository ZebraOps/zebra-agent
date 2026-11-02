"""能力注册表：MCP 工具 / Skill / 绑定。

原则：
- 工具与 skill 的**内容**留在文件里（tools/catalog.yaml、skills/*/SKILL.md），
  这里只同步元数据、启停状态与「对谁开放」。
- 运行时以这里为准裁剪模型能看到的工具集；RBAC 仍然是最后一道闸（两者都要过）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import yaml

from assistant.model_cli import _conn
from mcp_server.zebra_mcp.registry import ROOT, load_catalog

SKILLS_DIR = Path(os.environ.get("ZEBRA_SKILLS_DIR", ROOT / "skills"))


# ---------------- 工具 ----------------
def sync_tools() -> int:
    """把 catalog.yaml 的工具同步进 agent_tool（不覆盖 enabled）。"""
    catalog = load_catalog()
    n = 0
    with _conn() as conn, conn.cursor() as cur:
        for tool in catalog["tools"]:
            actions = [{"id": a["id"], "risk": a["risk"], "method": a["method"],
                        "path": a.get("gw_path") or a["path"]} for a in tool["actions"]]
            cur.execute(
                """INSERT INTO agent_tool (name, service, resource, risk_max, action_count, actions, descr, synced_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s, now())
                   ON CONFLICT (name) DO UPDATE
                     SET service=EXCLUDED.service, resource=EXCLUDED.resource,
                         risk_max=EXCLUDED.risk_max, action_count=EXCLUDED.action_count,
                         actions=EXCLUDED.actions, descr=EXCLUDED.descr, synced_at=now()""",
                (tool["name"], tool["service"], tool.get("resource", ""), tool["risk_max"],
                 len(actions), json.dumps(actions, ensure_ascii=False), tool.get("desc", "")),
            )
            n += 1
    return n


def list_tools() -> list[dict]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT name, service, resource, risk_max, action_count, actions, enabled, descr
                       FROM agent_tool ORDER BY service, name""")
        rows = cur.fetchall()
    out = []
    for name, service, resource, risk_max, action_count, actions, enabled, descr in rows:
        acts = json.loads(actions) if isinstance(actions, str) else (actions or [])
        out.append({"name": name, "service": service, "resource": resource, "risk_max": risk_max,
                    "action_count": action_count, "actions": acts, "enabled": enabled,
                    "desc": descr})
    return out


def set_tool_enabled(name: str, enabled: bool) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE agent_tool SET enabled = %s WHERE name = %s", (enabled, name))
        if cur.rowcount == 0:
            raise KeyError(name)


def enabled_tools() -> dict[str, bool]:
    """{工具名: 是否启用}；表空时视为全部启用（还没同步过）。"""
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT name, enabled FROM agent_tool")
        rows = dict(cur.fetchall())
    return rows


# ---------------- Skill ----------------
_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)


def _parse_skill(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="ignore")
    meta: dict = {}
    m = _FRONTMATTER.match(text)
    if m:
        try:
            meta = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError:
            meta = {}
    body = text[m.end():] if m else text
    name = str(meta.get("name") or path.parent.name)
    return {
        "name": name,
        "version": str(meta.get("version") or ""),
        "desc": str(meta.get("description") or "")[:300],
        "path": str(path),
        "hash": hashlib.sha256(body.encode("utf-8")).hexdigest()[:16],
    }


def sync_skills() -> int:
    """扫描 skills/*/SKILL.md，登记元数据与正文 hash。"""
    if not SKILLS_DIR.exists():
        return 0
    n = 0
    with _conn() as conn, conn.cursor() as cur:
        for skill_md in sorted(SKILLS_DIR.glob("*/SKILL.md")):
            meta = _parse_skill(skill_md)
            cur.execute(
                """INSERT INTO agent_skill (name, version, descr, path, hash, updated_at)
                   VALUES (%s,%s,%s,%s,%s, now())
                   ON CONFLICT (name) DO UPDATE
                     SET version=EXCLUDED.version, descr=EXCLUDED.descr, path=EXCLUDED.path,
                         hash=EXCLUDED.hash, updated_at=now()""",
                (meta["name"], meta["version"], meta["desc"], meta["path"], meta["hash"]),
            )
            n += 1
    return n


def list_skills() -> list[dict]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT name, version, descr, path, hash, enabled, updated_at FROM agent_skill ORDER BY name")
        rows = cur.fetchall()
    return [{"name": r[0], "version": r[1], "desc": r[2], "path": r[3], "hash": r[4],
             "enabled": r[5], "updated_at": str(r[6])} for r in rows]


def set_skill_enabled(name: str, enabled: bool) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE agent_skill SET enabled = %s WHERE name = %s", (enabled, name))
        if cur.rowcount == 0:
            raise KeyError(name)


def enabled_skill_names() -> list[str]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT name FROM agent_skill WHERE enabled")
        return [r[0] for r in cur.fetchall()]


# ---------------- 绑定 ----------------
def list_bindings(subject: str | None = None) -> list[dict]:
    sql = "SELECT id, subject, kind, target, allowed, note, created_at FROM agent_binding"
    args: tuple = ()
    if subject:
        sql += " WHERE subject = %s"
        args = (subject,)
    sql += " ORDER BY subject, kind, target"
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(sql, args)
        rows = cur.fetchall()
    return [{"id": r[0], "subject": r[1], "kind": r[2], "target": r[3], "allowed": r[4],
             "note": r[5], "created_at": str(r[6])} for r in rows]


def upsert_binding(subject: str, kind: str, target: str, allowed: bool, note: str = "") -> int:
    if kind not in ("tool", "skill"):
        raise ValueError("kind 只能是 tool 或 skill")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_binding (subject, kind, target, allowed, note)
               VALUES (%s,%s,%s,%s,%s)
               ON CONFLICT (subject, kind, target) DO UPDATE
                 SET allowed=EXCLUDED.allowed, note=EXCLUDED.note
               RETURNING id""",
            (subject, kind, target, allowed, note),
        )
        return int(cur.fetchone()[0])


def delete_binding(binding_id: int) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM agent_binding WHERE id = %s", (binding_id,))
        if cur.rowcount == 0:
            raise KeyError(binding_id)


def allowed_targets(subjects: list[str], kind: str) -> set[str] | None:
    """给定主体（user:xxx / role:yyy），返回被**显式允许**的 target 集合。

    没有任何绑定行 → 返回 None，表示「不额外限制」（沿用默认：只读工具全给）。
    有绑定行 → 返回集合，调用方只放行集合内的名字。
    """
    if not subjects:
        return None
    placeholders = ",".join(["%s"] * len(subjects))
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            f"""SELECT target, allowed FROM agent_binding
                WHERE kind = %s AND subject IN ({placeholders})""",
            (kind, *subjects),
        )
        rows = cur.fetchall()
    if not rows:
        return None
    return {t for t, allowed in rows if allowed}
