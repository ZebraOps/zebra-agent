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
ZH_FILE = Path(os.environ.get("ZEBRA_TOOL_ZH", ROOT / "tools" / "descriptions.zh.yaml"))


def _zh() -> dict:
    if not ZH_FILE.exists():
        return {}
    return yaml.safe_load(ZH_FILE.read_text(encoding="utf-8")) or {}


# ---------------- 工具 ----------------
def sync_tools() -> int:
    """把 catalog.yaml 的工具同步进 agent_tool（不覆盖 enabled）。"""
    catalog = load_catalog()
    zh = _zh()
    n = 0
    with _conn() as conn, conn.cursor() as cur:
        for tool in catalog["tools"]:
            zh_info = zh.get(tool["name"]) or {}
            actions = [{"id": a["id"], "risk": a["risk"], "method": a["method"],
                        "path": a.get("gw_path") or a["path"]} for a in tool["actions"]]
            cur.execute(
                """INSERT INTO agent_tool (name, service, resource, risk_max, action_count, actions,
                                            descr, title_zh, descr_zh, source, synced_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'catalog', now())
                   ON CONFLICT (name) DO UPDATE
                     SET service=EXCLUDED.service, resource=EXCLUDED.resource,
                         risk_max=EXCLUDED.risk_max, action_count=EXCLUDED.action_count,
                         actions=EXCLUDED.actions, descr=EXCLUDED.descr,
                         title_zh=EXCLUDED.title_zh, descr_zh=EXCLUDED.descr_zh, synced_at=now()""",
                (tool["name"], tool["service"], tool.get("resource", ""), tool["risk_max"],
                 len(actions), json.dumps(actions, ensure_ascii=False),
                 str(tool.get("description") or "")[:300],
                 zh_info.get("title", ""), zh_info.get("desc", "")),
            )
            n += 1
        # 清掉目录里已经不存在的工具：重构分组（如 cicd_k8s 拆成 cicd_k8s_*）后，
        # 旧行如果留着，模型会同时看到新旧两套，选错就变成调用了不存在的路由。
        names = [t["name"] for t in catalog["tools"]]
        cur.execute("DELETE FROM agent_tool WHERE source='catalog' AND NOT (name = ANY(%s))", (names,))
    return n


def verify_strengths() -> dict[tuple[str, str], str]:
    """每个写动作的验证强度：strong / medium / weak / unverifiable。

    合并顺序与运行时一致：generated → 手写（手写优先）。
    """
    from mcp_server.zebra_mcp.registry import GENERATED_VERIFY_RULES, VERIFY_RULES
    import yaml

    out: dict[tuple[str, str], str] = {}
    gen = GENERATED_VERIFY_RULES
    if gen.exists():
        data = yaml.safe_load(gen.read_text(encoding="utf-8")) or {}
        for r in data.get("rules") or []:
            out[(r["tool"], r["action"])] = r.get("strength") or "weak"
        for u in data.get("unverifiable") or []:
            out[(u["tool"], u["action"])] = "unverifiable"
    if VERIFY_RULES.exists():
        data = yaml.safe_load(VERIFY_RULES.read_text(encoding="utf-8")) or {}
        for r in data.get("rules") or []:
            out[(r["tool"], r["action"])] = "strong"      # 手写规则一律按强断言看待
    return out


def list_tools() -> list[dict]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT name, service, resource, risk_max, action_count, actions, enabled, descr,
                              title_zh, descr_zh, source
                       FROM agent_tool ORDER BY source, service, name""")
        rows = cur.fetchall()
    strengths = verify_strengths()
    out = []
    for (name, service, resource, risk_max, action_count, actions, enabled, descr,
         title_zh, descr_zh, source) in rows:
        acts = json.loads(actions) if isinstance(actions, str) else (actions or [])
        for a in acts:
            if a.get("risk") != "read":
                a["verify"] = strengths.get((name, a["id"]), "none")
        out.append({"name": name, "service": service, "resource": resource, "risk_max": risk_max,
                    "action_count": action_count, "actions": acts, "enabled": enabled,
                    "desc": descr, "title_zh": title_zh, "descr_zh": descr_zh,
                    "source": source})
    return out


def set_tool_enabled(name: str, enabled: bool) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE agent_tool SET enabled = %s WHERE name = %s", (enabled, name))
        if cur.rowcount == 0:
            raise KeyError(name)


def update_tool(name: str, *, title_zh: str | None = None, descr_zh: str | None = None,
                service: str | None = None, method: str | None = None, gw_path: str | None = None,
                perm: str | None = None, risk: str | None = None) -> None:
    """改一个已登记的工具。

    口径：
      - 中文名 / 中文说明：所有工具都能改（catalog 工具也是靠这两项让模型看懂的）；
      - 服务、方法、路径、权限点、风险：只允许改手工工具（source='manual'）。
        catalog 工具是同步出来的，改了下次同步就被覆盖，改它等于骗自己。
    """
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT source, actions FROM agent_tool WHERE name = %s", (name,))
        row = cur.fetchone()
        if not row:
            raise KeyError(name)
        source, actions = row[0], row[1]
        conn_kwargs = {"service": service, "method": method, "gw_path": gw_path,
                       "perm": perm, "risk": risk}
        if any(v is not None for v in conn_kwargs.values()) and source != "manual":
            raise ValueError("只有手工工具能改服务/方法/路径/风险（catalog 工具由路由同步生成）")

        sets, args = [], []
        for col, val in (("title_zh", title_zh), ("descr_zh", descr_zh)):
            if val is not None:
                sets.append(f"{col} = %s")
                args.append(val)
        if source == "manual":
            if risk is not None:
                if risk not in ("read", "write"):
                    raise ValueError("risk 只能是 read 或 write")
                sets.append("risk_max = %s")
                args.append(risk)
            if method is not None:
                method = method.upper()
                if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                    raise ValueError("method 不合法")
                sets.append("method = %s")
                args.append(method)
            if gw_path is not None:
                if not gw_path.startswith("/"):
                    raise ValueError("path 必须以 / 开头")
                sets.append("gw_path = %s")
                args.append(gw_path)
            if service is not None:
                sets.append("service = %s")
                args.append(service)
            if perm is not None:
                sets.append("perm = %s")
                args.append(perm)
            # actions 是 JSON，路径/风险改了要一起重建，否则 dispatch 读到的还是旧值
            acts = json.loads(actions) if isinstance(actions, str) else (actions or [])
            base = acts[0] if acts else {"id": "call"}
            base.update({"id": "call", "action": "call",
                         "method": method or base.get("method", "GET"),
                         "path": gw_path or base.get("path", ""),
                         "gw_path": gw_path or base.get("gw_path", ""),
                         "risk": risk or base.get("risk", "read")})
            sets.append("actions = %s")
            args.append(json.dumps([base]))
            sets.append("action_count = 1")

        if not sets:
            return
        args.append(name)
        cur.execute(f"UPDATE agent_tool SET {', '.join(sets)} WHERE name = %s", tuple(args))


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
        "body": body.strip(),
        "hash": hashlib.sha256(body.encode("utf-8")).hexdigest()[:16],
    }


def sync_skills(force: bool = False) -> int:
    """从 skills/*/SKILL.md 导入技能。

    **DB 是唯一事实来源**：已存在的技能默认不覆盖（force=True 才用文件覆盖），
    这样在页面上改过的正文不会被一次「重新扫描」冲掉。
    """
    if not SKILLS_DIR.exists():
        return 0
    n = 0
    with _conn() as conn, conn.cursor() as cur:
        for skill_md in sorted(SKILLS_DIR.glob("*/SKILL.md")):
            meta = _parse_skill(skill_md)
            cur.execute(
                """INSERT INTO agent_skill (name, version, descr, path, hash, body, updated_at)
                   VALUES (%s,%s,%s,%s,%s,%s, now())
                   ON CONFLICT (name) DO UPDATE
                     SET version=EXCLUDED.version, descr=EXCLUDED.descr, path=EXCLUDED.path,
                         hash=EXCLUDED.hash, body=EXCLUDED.body, updated_at=now()
                     WHERE %s""",
                (meta["name"], meta["version"], meta["desc"], meta["path"], meta["hash"],
                 meta["body"], bool(force)),
            )
            n += 1
    return n


def list_skills() -> list[dict]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT name, version, descr, path, hash, enabled, updated_at,
                              coalesce(length(body), 0)
                       FROM agent_skill ORDER BY name""")
        rows = cur.fetchall()
    return [{"name": r[0], "version": r[1], "desc": r[2], "path": r[3] or "", "hash": r[4],
             "enabled": r[5], "updated_at": str(r[6]), "body_chars": r[7]} for r in rows]


def get_skill(name: str) -> dict | None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT name, version, descr, path, hash, enabled, body, updated_at
                       FROM agent_skill WHERE name = %s""", (name,))
        r = cur.fetchone()
    if not r:
        return None
    return {"name": r[0], "version": r[1], "desc": r[2], "path": r[3] or "", "hash": r[4],
            "enabled": r[5], "body": r[6] or "", "updated_at": str(r[7])}


def update_skill(name: str, *, body: str | None = None, desc: str | None = None,
                 version: str | None = None, saved_by: str = "") -> None:
    sets, args = [], []
    if body is not None:
        sets += ["body = %s", "hash = %s"]
        args += [body, hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]]
    if desc is not None:
        sets.append("descr = %s")
        args.append(desc[:300])
    if version is not None:
        sets.append("version = %s")
        args.append(version)
    if not sets:
        return
    sets.append("updated_at = now()")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE agent_skill SET {', '.join(sets)} WHERE name = %s", (*args, name))
        if cur.rowcount == 0:
            raise KeyError(name)
    _snapshot_skill(name, action="save", saved_by=saved_by or "")


def visible_skills(subjects: list[str] | None = None) -> list[dict]:
    """当前主体能看到的技能（启用 + 绑定放行），只给元数据，不带正文。"""
    allowed = allowed_targets(subjects or [], "skill")
    out = []
    for row in list_skills():
        if not row.get("enabled", True):
            continue
        if allowed is not None and row["name"] not in allowed:
            continue
        out.append(row)
    return out


def record_skill_use(skill_name: str, *, session_id: int | None = None,
                     trace_id: str = "", how: str = "preload", actor: str = "") -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_skill_use (session_id, trace_id, skill_name, how, actor)
               VALUES (%s,%s,%s,%s,%s)""",
            (session_id, trace_id, skill_name, how, actor),
        )


def pick_skills(question: str, skills: list[dict], limit: int = 1) -> list[dict]:
    """按问题挑最相关的技能（简单关键词打分，不引入向量检索）。"""
    if not skills:
        return []
    q = question.lower()
    # 中文按 2 字滑窗，英文按词
    grams = {q[i:i + 2] for i in range(len(q) - 1) if q[i:i + 2].strip()}
    words = {w for w in re.findall(r"[a-z][a-z0-9_-]{2,}", q)}
    scored = []
    for sk in skills:
        text = f"{sk['name']} {sk.get('desc', '')}".lower()
        score = sum(2 for w in words if w in text)
        score += sum(1 for g in grams if g in text)
        scored.append((score, sk))
    scored.sort(key=lambda x: -x[0])
    best = [sk for sc, sk in scored if sc > 0][:limit]
    return best


def _snapshot_skill(name: str, *, action: str = "save", saved_by: str = "", note: str = "") -> None:
    """把技能**当前状态**写一条历史快照（不可变）。"""
    row = get_skill(name)
    if not row:
        return
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_skill_history (name, version, descr, body, hash, saved_by, action, note)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (row["name"], row["version"], row["desc"], row["body"], row["hash"],
             saved_by, action, note),
        )


def list_skill_history(name: str, limit: int = 30) -> list[dict]:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id, version, descr, length(body), hash, saved_at, saved_by, action, note
               FROM agent_skill_history WHERE name = %s ORDER BY id DESC LIMIT %s""",
            (name, limit),
        )
        rows = cur.fetchall()
    return [{"id": r[0], "version": r[1], "desc": r[2], "chars": r[3], "hash": r[4],
             "saved_at": str(r[5]), "saved_by": r[6], "action": r[7], "note": r[8]}
            for r in rows]


def get_skill_history(history_id: int) -> dict | None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT id, name, version, descr, body, hash FROM agent_skill_history
                       WHERE id = %s""", (history_id,))
        r = cur.fetchone()
    if not r:
        return None
    return {"id": r[0], "name": r[1], "version": r[2], "desc": r[3], "body": r[4], "hash": r[5]}


def rollback_skill(name: str, history_id: int, saved_by: str = "") -> None:
    """回退到某个历史版本：把该快照写回当前，并**再记一条 action=rollback 的历史**。"""
    snap = get_skill_history(history_id)
    if not snap or snap["name"] != name:
        raise KeyError(history_id)
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE agent_skill SET version=%s, descr=%s, body=%s, hash=%s, updated_at=now()
               WHERE name=%s""",
            (snap["version"], snap["desc"], snap["body"], snap["hash"], name),
        )
        if cur.rowcount == 0:
            raise KeyError(name)
    _snapshot_skill(name, action="rollback", saved_by=saved_by, note=f"回退到 #{history_id}")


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


# ---------------- 手动新增 ----------------
def add_manual_tool(*, name: str, service: str, method: str, gw_path: str, perm: str = "",
                    risk: str = "read", descr_zh: str = "", title_zh: str = "") -> None:
    """登记一个自定义工具：直接映射到网关的一个接口。

    约束：risk 只能是 read/write（destructive 不允许手工登记），method 只允许 GET/POST/PUT/PATCH/DELETE。
    仍受 RBAC 约束 —— 网关上的权限点不存在，调了就是 403。
    """
    if not re.fullmatch(r"[a-z0-9_]{3,40}", name):
        raise ValueError("工具名只能用小写字母、数字、下划线（3-40 字符）")
    if risk not in ("read", "write"):
        raise ValueError("risk 只能是 read 或 write")
    method = method.upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise ValueError("method 不合法")
    if not gw_path.startswith("/"):
        raise ValueError("path 必须以 / 开头（网关路径，例如 /rbac/users）")
    actions = [{"id": "call", "risk": risk, "method": method, "path": gw_path}]
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_tool (name, service, resource, risk_max, action_count, actions,
                                      descr, title_zh, descr_zh, source, method, gw_path, perm, synced_at)
               VALUES (%s,%s,%s,%s,1,%s,%s,%s,%s,'manual',%s,%s,%s, now())
               ON CONFLICT (name) DO UPDATE
                 SET service=EXCLUDED.service, risk_max=EXCLUDED.risk_max, action_count=1,
                     actions=EXCLUDED.actions, descr=EXCLUDED.descr, title_zh=EXCLUDED.title_zh,
                     descr_zh=EXCLUDED.descr_zh, source='manual', method=EXCLUDED.method,
                     gw_path=EXCLUDED.gw_path, perm=EXCLUDED.perm, synced_at=now()""",
            (name, service, "", risk, json.dumps(actions, ensure_ascii=False),
             descr_zh, title_zh, descr_zh, method, gw_path, perm),
        )


def manual_tools() -> list[dict]:
    """把手工登记的工具转成 catalog 形状，供 build_toolset 直接使用。"""
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT name, service, risk_max, method, gw_path, perm, title_zh, descr_zh
                       FROM agent_tool WHERE source = 'manual' AND enabled""")
        rows = cur.fetchall()
    out = []
    for name, service, risk_max, method, gw_path, perm, title_zh, descr_zh in rows:
        out.append({
            "name": name, "service": service, "resource": "custom", "risk_max": risk_max,
            "description": descr_zh or title_zh or name,
            "actions": [{"id": "call", "action": "call", "method": method, "path": gw_path,
                         "gw_path": gw_path, "perm": perm or f"{service}:{name}:call",
                         "risk": risk_max, "params": []}],
        })
    return out


def create_skill(*, name: str, desc: str, body: str, version: str = "1.0.0") -> None:
    """新建技能：正文直接入库（不再落文件）。"""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,48}", name):
        raise ValueError("skill 名只能用小写字母、数字和连字符（3-50 字符）")
    if not desc.strip():
        raise ValueError("中文描述必须填，模型要靠它判断什么时候用这个技能")
    target = None
    digest = hashlib.sha256(body.strip().encode("utf-8")).hexdigest()[:16]
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_skill (name, version, descr, path, hash, body, updated_at)
               VALUES (%s,%s,%s,'',%s,%s, now())
               ON CONFLICT (name) DO UPDATE
                 SET version=EXCLUDED.version, descr=EXCLUDED.descr,
                     hash=EXCLUDED.hash, body=EXCLUDED.body, updated_at=now()""",
            (name, version, desc.strip(), digest, body.strip()),
        )
    _snapshot_skill(name, action="create")
    return target
