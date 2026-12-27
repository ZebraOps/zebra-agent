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
    "awaiting_approval": {"acting", "plan", "aborted"},  # 审批被驳回时允许退回 plan 修订方案
    "acting": {"verifying", "aborted"},
    "verifying": {"closed", "plan", "aborted"},      # 验证失败回到 plan
    "closed": set(),
    "aborted": set(),
}

_COLS_READY = False


def ensure_extra_columns(conn) -> None:
    """幂等补齐双事件关联与复盘草稿字段，无需手工跑迁移脚本。"""
    global _COLS_READY
    if _COLS_READY:
        return
    with conn.cursor() as cur:
        cur.execute(
            """ALTER TABLE agent_incident
               ADD COLUMN IF NOT EXISTS alert_incident_id BIGINT,
               ADD COLUMN IF NOT EXISTS source_alert_id BIGINT,
               ADD COLUMN IF NOT EXISTS postmortem_doc_id BIGINT"""
        )
    _COLS_READY = True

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


def advance_for_approval(store, approval_id: int, *, actor: str) -> dict:
    """写操作完成后，按**事实**推进关联事件（awaiting_approval → acting → verifying → closed）。

    为什么由系统推而不是让模型自己调：
    - acting 必须指向真实的 tool_call、closed 必须基于 verified —— 这些是数据事实，
      模型自报「我推进了」既不可信也不可审计；
    - 放在写路径里（写完就推）才不会有「忘了调 auto-advance」的漏。

    返回 {"ok": bool, "steps": [...], "reason": 可选}，任何异常都由调用方降级处理
    （事件推进失败不能让写操作本身背上失败）。
    """
    with store._conn.cursor() as cur:
        cur.execute("""SELECT id, state FROM agent_incident
                       WHERE approval_id = %s ORDER BY id DESC LIMIT 1""", (approval_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "reason": "no_incident", "steps": []}
        incident_id, state = int(row[0]), row[1]

        cur.execute("""SELECT id, verify_status, result FROM agent_tool_call
                       WHERE approval_id = %s AND dry_run = false
                         AND COALESCE(args->>'action','') NOT LIKE 'rollback:%%'
                       ORDER BY id DESC LIMIT 1""", (approval_id,))
        tc = cur.fetchone()

    steps: list[str] = []
    if not tc:
        return {"ok": False, "reason": "no_tool_call", "incident_id": incident_id, "steps": steps}
    tool_call_id, verify_status, verify_result = int(tc[0]), tc[1], tc[2]
    inc = Incidents(store)

    if state == "awaiting_approval":
        inc.advance(incident_id, "acting", actor=actor,
                    note="审批已通过，写操作已执行（自动推进）",
                    approval_id=approval_id, tool_call_ids=[tool_call_id])
        steps.append("awaiting_approval→acting")
        state = "acting"

    if state == "acting":
        if verify_status == "verified":
            inc.advance(incident_id, "verifying", actor=actor, note="回查验证通过（自动推进）",
                        verify_result=verify_result if isinstance(verify_result, dict) else {"status": "verified"})
            steps.append("acting→verifying")
            inc.advance(incident_id, "closed", actor=actor, note="验证通过，事件关闭（自动推进）")
            steps.append("verifying→closed")
        else:
            steps.append(f"停在 acting：验证状态 {verify_status or '未验证'}，不自动关闭")

    return {"ok": True, "incident_id": incident_id, "steps": steps, "verify_status": verify_status}
