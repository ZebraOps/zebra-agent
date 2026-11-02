"""incident 状态机：把一次故障处理变成有状态、可回放的对象。

    observe → hypothesize → plan → awaiting_approval → acting → verifying → closed
       ↘────────────── 任意状态 → aborted ──────────────↗
                             verifying 失败 → 退回 plan

每个目标状态都有前置字段要求（见 REQUIRED），缺字段不许迁移：
这样不会出现"方案都没写就进待审批"的假流程。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

try:
    from .store import Store, dsn
except ImportError:                                   # 直接跑脚本时
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from store import Store, dsn                      # type: ignore[no-redef]

STATES = ["observe", "hypothesize", "plan", "awaiting_approval", "acting", "verifying", "closed", "aborted"]

# 允许的迁移
TRANSITIONS: dict[str, set[str]] = {
    "observe": {"hypothesize", "aborted"},
    "hypothesize": {"plan", "aborted"},
    "plan": {"awaiting_approval", "aborted"},
    "awaiting_approval": {"acting", "aborted"},
    "acting": {"verifying", "aborted"},
    "verifying": {"closed", "plan", "aborted"},      # 验证失败回到 plan
    "closed": set(),
    "aborted": set(),
}

# 进入某状态必须提供的字段
REQUIRED: dict[str, tuple[str, ...]] = {
    "observe": ("symptom",),
    "hypothesize": ("hypothesis",),
    "plan": ("plan",),
    "awaiting_approval": ("approval_id",),
    "acting": ("tool_call_ids",),
    "verifying": ("verify_result",),
}


class IncidentError(RuntimeError):
    pass


class Incidents:
    def __init__(self, store: Store):
        if not store.available:
            raise IncidentError("PG 不可用，incident 需要数据库")
        self.store = store
        self.conn = store._conn          # 复用同一连接

    # ---------- 创建 ----------
    def create(self, *, title: str, actor: str, severity: str = "medium", symptom: str,
               origin: str = "human") -> int:
        if severity not in ("low", "medium", "high", "critical"):
            raise IncidentError(f"severity 必须是 low/medium/high/critical，收到 {severity}")
        with self.conn.cursor() as cur:
            cur.execute(
                """INSERT INTO agent_incident (title, severity, state, actor, symptom, trace_id, origin)
                   VALUES (%s,%s,'observe',%s,%s,%s,%s) RETURNING id""",
                (title, severity, actor, symptom, self.store._trace_id, origin),
            )
            iid = cur.fetchone()[0]
            cur.execute(
                """INSERT INTO agent_incident_event (incident_id, from_state, to_state, actor, note)
                   VALUES (%s,NULL,'observe',%s,%s)""",
                (iid, actor, symptom),
            )
        return iid

    # ---------- 迁移 ----------
    def advance(self, incident_id: int, to_state: str, *, actor: str, note: str = "",
                payload: dict | None = None, **fields: Any) -> dict:
        cur_row = self.get(incident_id)
        if not cur_row:
            raise IncidentError(f"incident {incident_id} 不存在")
        frm = cur_row["state"]

        if to_state not in STATES:
            raise IncidentError(f"未知状态 {to_state}，可选：{STATES}")
        if to_state not in TRANSITIONS.get(frm, set()):
            raise IncidentError(f"不允许的迁移：{frm} → {to_state}（允许：{sorted(TRANSITIONS.get(frm, []))}）")

        missing = [f for f in REQUIRED.get(to_state, ()) if fields.get(f) in (None, "", [], {})]
        if missing:
            raise IncidentError(f"进入 {to_state} 缺少字段：{missing}")

        # 进入 acting 前，审批单必须是 approved
        if to_state == "acting" and fields.get("approval_id"):
            appr = self.store.get_approval(int(fields["approval_id"]))
            if not appr:
                raise IncidentError(f"审批单 {fields['approval_id']} 不存在")
            if appr["status"] not in ("approved", "executed"):
                raise IncidentError(
                    f"审批单状态是 {appr['status']}，只有 approved/executed 才能进入 acting")

        sets, params = ["state = %s", "updated_at = now()"], [to_state]
        for col in ("symptom", "hypothesis", "plan", "approval_id", "tool_call_ids", "verify_result"):
            if col in fields and fields[col] is not None:
                sets.append(f"{col} = %s")
                val = fields[col]
                params.append(json.dumps(val, ensure_ascii=False)
                              if isinstance(val, (dict, list)) and col != "tool_call_ids" else val)
        if to_state in ("closed", "aborted"):
            sets.append("closed_at = now()")
        params.append(incident_id)

        with self.conn.cursor() as cur:
            cur.execute(f"UPDATE agent_incident SET {', '.join(sets)} WHERE id = %s", params)
            cur.execute(
                """INSERT INTO agent_incident_event (incident_id, from_state, to_state, actor, note, payload)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (incident_id, frm, to_state, actor, note,
                 json.dumps(payload, ensure_ascii=False) if payload else None),
            )
        return self.get(incident_id)

    # ---------- 查询 ----------
    def get(self, incident_id: int) -> dict | None:
        import psycopg2.extras
        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM agent_incident WHERE id = %s", (incident_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def timeline(self, incident_id: int) -> list[dict]:
        import psycopg2.extras
        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """SELECT ts, from_state, to_state, actor, note FROM agent_incident_event
                   WHERE incident_id = %s ORDER BY ts""", (incident_id,))
            return [dict(r) for r in cur.fetchall()]

    def list_open(self, limit: int = 20) -> list[dict]:
        import psycopg2.extras
        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """SELECT id, created_at, title, severity, state, actor FROM agent_incident
                   WHERE state NOT IN ('closed','aborted') ORDER BY created_at DESC LIMIT %s""", (limit,))
            return [dict(r) for r in cur.fetchall()]
