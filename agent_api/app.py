"""zebra-agent-api —— 页面与数据库之间的那一层（端口 4125）。

为什么需要它：页面不能直连 PG，也不该把状态机规则写进前端。所有 UI 动作
（推进 incident、批准/驳回写操作、回滚、看审计）都通过这里的 REST 接口。

安全：默认只监听 127.0.0.1，不对外暴露；如需经网关暴露，先在网关加路由并
在 Access 里加策略。

启动：
    F:/code/.venv-mcp/Scripts/python.exe -m uvicorn agent_api.app:app --port 4125 --host 127.0.0.1
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp_server" / "zebra_mcp"))

from incidents import IncidentError, Incidents, STATES          # noqa: E402
from store import Store                                         # noqa: E402

from .auth import Principal, require                             # noqa: E402
from . import settings as settings_mod                            # noqa: E402

AUDIT_LOG = ROOT / "logs" / "tool_calls.jsonl"

app = FastAPI(title="zebra-agent-api", version="0.1.0",
              description="ZebraOps AI Native 控制面：事件、审批、审计")

# Prometheus 指标（/metrics，仅本机 127.0.0.1 可达）
from zebra_metrics import setup_metrics  # noqa: E402

setup_metrics(app, "zebra-agent-api")

# 平台全局配置：/api/settings 给页面（RBAC 权限点），/internal/settings 给服务侧（内网 token）
app.include_router(settings_mod.router, prefix="/api")
app.include_router(settings_mod.internal_router, prefix="/internal")


@app.on_event("startup")
def _start_deploy_guard() -> None:
    try:
        from . import deploy_guard
        deploy_guard.start_background_watcher(AUDIT_LOG, Store)
    except Exception:  # noqa: BLE001
        pass

def store_for(actor: str = "page") -> Store:
    s = Store(AUDIT_LOG, actor=actor)
    if not s.available:
        s.close()
        raise HTTPException(503, "PostgreSQL 不可用，检查 deploy/local/stack.env 里的 PG_*")
    return s


def _actor_of(principal: Principal | None, fallback: str) -> str:
    if principal is not None:
        who = (principal.name or principal.sub or "").strip()
        if who:
            return who
    return fallback


# ---------------- 请求体 ----------------
class IncidentFromAlertIn(BaseModel):
    alert_incident_id: int | None = None
    alert_id: int | None = None
    title: str | None = None


class PostmortemIn(BaseModel):
    collection_id: int | None = None


class IncidentCreate(BaseModel):
    title: str
    symptom: str
    severity: str = "medium"
    actor: str = "page"


class IncidentAdvance(BaseModel):
    to_state: str
    actor: str = "page"
    note: str = ""
    symptom: str | None = None
    hypothesis: str | None = None
    plan: dict | None = None
    approval_id: int | None = None
    tool_call_ids: list[int] | None = None
    verify_result: dict | None = None


class WriteResolve(BaseModel):
    exec_state: str = "unknown"      # done / failed / unknown（人工核对结果）
    note: str = ""


class ApprovalDecision(BaseModel):
    approve: bool
    by: str = "page"


# ---------------- 基础 ----------------
@app.get("/health")
def health() -> dict:
    with Store(AUDIT_LOG, actor="health") as s:
        return {"status": "ok", "service": "zebra-agent-api", "pg": s.available}


@app.get("/api/stats")
def stats(_: Principal = Depends(require('agent:read'))) -> dict:
    with store_for() as s, s._conn.cursor() as cur:
        def count_sql(sql: str) -> int:
            cur.execute(sql)
            return int(cur.fetchone()[0])

        pending = count_sql("SELECT count(*) FROM agent_approval WHERE status='pending'")
        open_inc = count_sql("SELECT count(*) FROM agent_incident WHERE state NOT IN ('closed','aborted')")
        unverified = count_sql("SELECT count(*) FROM v_unverified_writes")
        calls = count_sql("SELECT count(*) FROM agent_tool_call")
    return {"pending_approvals": pending, "open_incidents": open_inc,
            "unverified_writes": unverified, "tool_calls": calls}


# ---------------- incident ----------------
@app.get("/api/incidents")
def list_incidents(
    state: str = Query("open", description="open|all|closed|aborted 或具体状态"),
    q: str = Query("", description="搜索标题 / 症状 / 编号"),
    since: str = Query("", description="创建时间下限，YYYY-MM-DD"),
    until: str = Query("", description="创建时间上限，YYYY-MM-DD（含当天）"),
    states: str = Query("", description="逗号分隔的多状态过滤，优先于 state"),
    actor: str = Query("", description="操作人（精确匹配）"),
    sort: str = Query("desc", description="desc=最新在前（默认）；asc=按创建时间正序，看演进用"),
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: Principal = Depends(require('agent:read'))):
    """事件列表：关键字 / 时间范围 / 多状态 / 操作人 / 排序 / 分页。

    以前只有 state 一个开关，翻历史只能靠“全部 + 目视”，复盘时没法定位。
    """
    where, args = [], []

    wanted = [x.strip() for x in states.split(",") if x.strip()]
    if wanted:
        where.append("state = ANY(%s)")
        args.append(wanted)
    elif state == "open":
        where.append("state NOT IN ('closed','aborted')")
    elif state not in ("", "all"):
        where.append("state = %s")
        args.append(state)

    kw = q.strip()
    if kw:
        like = f"%{kw}%"
        where.append("(title ILIKE %s OR COALESCE(symptom,'') ILIKE %s OR CAST(id AS TEXT) = %s)")
        args += [like, like, kw]

    if since:
        where.append("created_at >= %s::date")
        args.append(since)
    if until:
        # 含当天：< 次日零点
        where.append("created_at < (%s::date + INTERVAL '1 day')")
        args.append(until)

    who = actor.strip()
    if who:
        where.append("actor = %s")
        args.append(who)

    # 复盘看演进用正序；日常排查用倒序（默认）
    order = "created_at ASC, id ASC" if sort.lower() == "asc" else "id DESC"

    cond = ("WHERE " + " AND ".join(where)) if where else ""
    with store_for() as s, s._conn.cursor() as cur:
        from incidents import ensure_extra_columns
        ensure_extra_columns(s._conn)
        cur.execute(f"SELECT count(*) FROM agent_incident {cond}", args)
        total = int(cur.fetchone()[0])
        cur.execute(
            f"""SELECT id, created_at, title, severity, state, actor, origin, symptom,
                       alert_incident_id, source_alert_id, postmortem_doc_id
                FROM agent_incident {cond}
                ORDER BY {order} LIMIT %s OFFSET %s""",
            args + [limit, offset],
        )
        rows = cur.fetchall()

    items = [{
        "id": r[0], "created_at": r[1].isoformat(), "title": r[2], "severity": r[3],
        "state": r[4], "actor": r[5], "origin": r[6], "symptom": r[7],
        "alert_incident_id": r[8], "source_alert_id": r[9], "postmortem_doc_id": r[10],
    } for r in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@app.get("/api/incidents/facets")
def incident_facets(_: Principal = Depends(require('agent:read'))):
    """筛选下拉的真实选项：操作人清单 + 各状态的事件数。"""
    with store_for() as s, s._conn.cursor() as cur:
        cur.execute("SELECT actor, count(*) FROM agent_incident GROUP BY actor ORDER BY count(*) DESC")
        actors = [{"value": a, "count": int(c)} for a, c in cur.fetchall() if a]
        cur.execute("SELECT state, count(*) FROM agent_incident GROUP BY state")
        states = {st: int(c) for st, c in cur.fetchall()}
    return {"actors": actors, "states": states}


@app.post("/api/incidents/from-alert")
def create_incident_from_alert(body: IncidentFromAlertIn,
                               p: Principal = Depends(require('agent:incident:write'))):
    """从 ZebraAlert 聚合事件簇或单条告警一键升级为 AI 协同排障事件（幂等防重）。"""
    from .postmortem import promote_from_alert
    who = _actor_of(p, "page")
    with store_for(who) as s:
        return promote_from_alert(
            s, Incidents, who=who,
            alert_incident_id=body.alert_incident_id,
            alert_id=body.alert_id,
            title_override=body.title,
        )


@app.post("/api/incidents/{incident_id}/postmortem")
def incident_postmortem(incident_id: int,
                        body: PostmortemIn | None = None,
                        authorization: str | None = Header(default=None),
                        p: Principal = Depends(require('agent:incident:write'))):
    """基于真实事件时间线、审批快照与 Verify 证据，在 ZebraRAG 生成 draft 复盘草稿。"""
    from .postmortem import create_incident_postmortem_draft
    token = (authorization or "").partition(" ")[2].strip()
    if not token:
        raise HTTPException(401, "Bearer token 为空")
    who = _actor_of(p, "page")
    with store_for(who) as s:
        return create_incident_postmortem_draft(
            s, Incidents, incident_id=incident_id, token=token,
            collection_id=body.collection_id if body else None,
        )


@app.post("/api/incidents")
def create_incident(body: IncidentCreate,
                    p: Principal = Depends(require('agent:incident:write')),
                    x_origin: str = Header(default="human")):
    who = _actor_of(p, body.actor)
    is_agent_origin = (
        x_origin == "agent"
        or p.is_agent
        or str(body.actor or "").lower().startswith(("xiaoma", "agent"))
    )
    with store_for(who) as s:
        try:
            iid = Incidents(s).create(title=body.title, actor=who,
                                      severity=body.severity, symptom=body.symptom,
                                      origin="agent" if is_agent_origin else "human")
        except IncidentError as exc:
            raise HTTPException(400, str(exc)) from exc
    return {"id": iid, "state": "observe"}


@app.get("/api/incidents/{incident_id}")
def get_incident(incident_id: int, _: Principal = Depends(require('agent:read'))):
    with store_for() as s:
        inc = Incidents(s)
        row = inc.get(incident_id)
        if not row:
            raise HTTPException(404, "incident 不存在")
        timeline = inc.timeline(incident_id)
        calls: list[dict] = []
        if row.get("approval_id"):
            with s._conn.cursor() as cur:
                cur.execute("""SELECT id, tool, perm, risk, approved_by, verify_status, rollback_of, created_at
                               FROM agent_tool_call WHERE approval_id = %s ORDER BY id""",
                            (row["approval_id"],))
                cols = [c[0] for c in cur.description]
                calls = [dict(zip(cols, r)) for r in cur.fetchall()]
    return {"incident": row, "timeline": timeline, "tool_calls": calls}


@app.post("/api/incidents/{incident_id}/advance")
def advance_incident(incident_id: int, body: IncidentAdvance,
                     p: Principal = Depends(require('agent:incident:write'))):
    who = _actor_of(p, body.actor)
    with store_for(who) as s:
        try:
            row = Incidents(s).advance(
                incident_id, body.to_state, actor=who, note=body.note,
                symptom=body.symptom, hypothesis=body.hypothesis, plan=body.plan,
                approval_id=body.approval_id, tool_call_ids=body.tool_call_ids,
                verify_result=body.verify_result)
        except IncidentError as exc:
            raise HTTPException(400, str(exc)) from exc
    return {"incident": row}


class AutoAdvanceIn(BaseModel):
    approval_id: int
    actor: str = "xiaoma"


@app.post("/api/incidents/auto-advance")
def auto_advance(body: AutoAdvanceIn,
                 _: Principal = Depends(require('agent:incident:write'))):
    """写操作执行/验证完成后，自动推进关联事件。

    为什么放控制面而不是让模型自己推：状态机要求 acting 必须指向真实 tool_call、
    closed 必须指向 verified。这些是**事实**，该由系统按数据推，不该由模型自报。
    """
    with store_for(body.actor) as s:
        with s._conn.cursor() as cur:
            cur.execute("""SELECT id, state FROM agent_incident
                           WHERE approval_id = %s ORDER BY id DESC LIMIT 1""",
                        (body.approval_id,))
            row = cur.fetchone()
        if not row:
            return {"ok": False, "reason": "no_incident", "steps": []}
        incident_id, state = int(row[0]), row[1]

        with s._conn.cursor() as cur:
            cur.execute("""SELECT id, verify_status, result FROM agent_tool_call
                           WHERE approval_id = %s AND dry_run = false
                             AND COALESCE(args->>'action','') NOT LIKE 'rollback:%%'
                           ORDER BY id DESC LIMIT 1""", (body.approval_id,))
            tc = cur.fetchone()
        tool_call_id = int(tc[0]) if tc else None
        verify_status = tc[1] if tc else None
        verify_result = tc[2] if tc else None

        inc = Incidents(s)
        steps: list[str] = []
        try:
            if state == "awaiting_approval" and tool_call_id:
                inc.advance(incident_id, "acting", actor=body.actor, note="审批已通过，写操作已执行（自动推进）",
                            approval_id=body.approval_id, tool_call_ids=[tool_call_id])
                steps.append("awaiting_approval→acting")
                state = "acting"

            if state == "acting" and tool_call_id:
                if verify_status == "verified":
                    inc.advance(incident_id, "verifying", actor=body.actor,
                                note="回查验证通过（自动推进）",
                                verify_result=verify_result if isinstance(verify_result, dict) else {"status": "verified"})
                    steps.append("acting→verifying")
                    inc.advance(incident_id, "closed", actor=body.actor,
                                note="验证通过，事件关闭（自动推进）")
                    steps.append("verifying→closed")
                else:
                    steps.append(f"停在 acting：验证状态 {verify_status or '未验证'}，不自动关闭")
        except IncidentError as exc:
            return {"ok": False, "reason": str(exc), "steps": steps, "incident_id": incident_id}
    return {"ok": True, "incident_id": incident_id, "steps": steps,
            "verify_status": verify_status}


# ---------------- 审批 ----------------
@app.get("/api/approvals")
def list_approvals(status: str = "pending", limit: int = 20, offset: int = 0,
                   _: Principal = Depends(require('agent:read'))):
    """审批列表：支持分页。

    审批单只增不减，凭据差事会越堆越多；以前固定 LIMIT 50 没有翻页，
    第 51 条之后在界面上永远看不到（也搜不到），等于数据在系统里消失。
    """
    with store_for() as s, s._conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM agent_approval WHERE (%s = 'all' OR status = %s)",
                    (status, status))
        total = int(cur.fetchone()[0])
        cur.execute("""SELECT a.id, a.created_at, a.tool, a.action, a.perm, a.risk, a.args,
                              a.pre_state, a.status, a.requested_by, a.decided_by, a.origin,
                              a.executed_at, a.decided_at, a.rolled_back_at, a.error, a.session_id,
                              (SELECT tc.verify_status FROM agent_tool_call tc
                                WHERE tc.approval_id = a.id AND tc.dry_run = false
                                  AND COALESCE(tc.args->>'action','') NOT LIKE 'rollback:%%'
                                ORDER BY tc.id DESC LIMIT 1) AS verify_status,
                              (SELECT tc.id FROM agent_tool_call tc
                                WHERE tc.approval_id = a.id AND tc.dry_run = false
                                  AND COALESCE(tc.args->>'action','') NOT LIKE 'rollback:%%'
                                ORDER BY tc.id DESC LIMIT 1) AS tool_call_id
                       FROM agent_approval a WHERE (%s = 'all' OR a.status = %s)
                       ORDER BY a.id DESC LIMIT %s OFFSET %s""",
                    (status, status, limit, offset))
        cols = [c[0] for c in cur.description]
        return {"items": [dict(zip(cols, r)) for r in cur.fetchall()], "total": total}


@app.post("/api/approvals/{approval_id}/decide")
def decide_approval(approval_id: int, body: ApprovalDecision,
                    principal: Principal = Depends(require('agent:approval:decide'))):
    who = _actor_of(principal, body.by)
    with store_for(who) as s:
        row = s.get_approval(approval_id)
        if not row:
            raise HTTPException(404, "审批单不存在")
        if row["status"] != "pending":
            raise HTTPException(409, f"审批单状态是 {row['status']}，只能处理 pending")
        ok = s.decide(approval_id, approve=body.approve, by=who)
        # 若审批单被驳回且有关联的 awaiting_approval 事件，自动退回 plan 供修订，避免状态机卡死
        if ok and not body.approve:
            try:
                with s._conn.cursor() as cur:
                    cur.execute(
                        """SELECT id, plan FROM agent_incident
                           WHERE approval_id = %s AND state = 'awaiting_approval'
                           ORDER BY id DESC LIMIT 1""",
                        (approval_id,),
                    )
                    inc_row = cur.fetchone()
                if inc_row:
                    Incidents(s).advance(
                        int(inc_row[0]), "plan", actor=who,
                        note=f"审批单 #{approval_id} 已驳回，自动退回方案修订",
                        plan=inc_row[1] if isinstance(inc_row[1], dict) else {"steps": ["请根据驳回意见修订处置方案"]},
                    )
            except Exception:  # noqa: BLE001
                pass
    return {"ok": ok, "status": "approved" if body.approve else "rejected"}


@app.post("/api/approvals/{approval_id}/rollback")
def rollback_approval_endpoint(approval_id: int,
                               authorization: str | None = Header(default=None),
                               principal: Principal = Depends(require('agent:approval:decide'))):
    """把已执行的写操作退回去（只有「改」类有回滚规则的动作可回滚）。"""
    from agent_api.rollback import RollbackError, rollback_approval

    token = (authorization or "").partition(" ")[2].strip()
    if not token:
        raise HTTPException(401, "Bearer token 为空")
    with store_for(_actor_of(principal, "rollback")) as s:
        try:
            return rollback_approval(store=s,
                                     gateway=os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121"),
                                     token=token, approval_id=approval_id)
        except RollbackError as exc:
            raise HTTPException(400, str(exc)) from exc


# ---------------- 写入对账（两阶段记账的另一半）----------------
@app.get("/api/writes/pending")
def pending_writes(older_than_minutes: int = 0, _: Principal = Depends(require('agent:read'))):
    """exec_state=inflight 的写操作：执行了但没补上结果，**可能已经生效**。"""
    with store_for() as s:
        return {"items": s.pending_writes(older_than_minutes)}


@app.post("/api/writes/{call_id}/resolve")
def resolve_write(call_id: int, body: WriteResolve,
                  _: Principal = Depends(require('agent:approval:decide'))):
    with store_for() as s:
        try:
            s.resolve_write(call_id, exec_state=body.exec_state, note=body.note)
        except KeyError:
            raise HTTPException(404, "这条写入不存在或已核对过")
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    return {"ok": True, "call_id": call_id, "exec_state": body.exec_state}


# ---------------- 审计 ----------------
@app.get("/api/tool-calls")
def list_tool_calls(limit: int = 50, risk: str | None = None,
                    _: Principal = Depends(require('agent:read'))):
    sql = """SELECT id, created_at, tool, perm, risk, approved_by, verify_status,
                    approval_id, rollback_of, duration_ms, error
             FROM agent_tool_call """
    params: list[Any] = []
    if risk:
        sql += "WHERE risk = %s "
        params.append(risk)
    sql += "ORDER BY id DESC LIMIT %s"
    params.append(limit)
    with store_for() as s, s._conn.cursor() as cur:
        cur.execute(sql, params)
        cols = [c[0] for c in cur.description]
        return {"items": [dict(zip(cols, r)) for r in cur.fetchall()]}


@app.get("/api/incidents/{incident_id}/timeline")
def incident_timeline(incident_id: int, _: Principal = Depends(require('agent:read'))):
    with store_for() as s:
        return {"items": Incidents(s).timeline(incident_id)}


@app.get("/api/topology")
def topology(_: Principal = Depends(require('agent:read')),
             authorization: str | None = Header(default=None),
             force: bool = False) -> dict:
    """系统与业务服务拓扑 + 实时健康。前端「系统架构」页用；5 秒缓存，force=true 强制重探。"""
    from .topology import snapshot
    token = (authorization or "").partition(" ")[2].strip() or None
    return snapshot(force=force, token=token)


@app.get("/api/deploy-watches")
def get_deploy_watches(task_ids: str = Query("", description="逗号分隔的发布任务 ID"),
                       limit: int = Query(50, ge=1, le=200),
                       _: Principal = Depends(require('agent:read'))) -> dict:
    """查询发布后观察窗守卫状态（observing / passed / alert_triggered）。"""
    from . import deploy_guard
    ids = [int(x.strip()) for x in task_ids.split(",") if x.strip().isdigit()]
    with store_for("deploy-guard") as s:
        deploy_guard.evaluate_watches(s)
        items = deploy_guard.list_watches(s, task_ids=ids or None, limit=limit)
    return {"items": items}


@app.post("/api/deploy-watches/evaluate")
def run_deploy_watches(_: Principal = Depends(require('agent:incident:write'))) -> dict:
    """立即执行一轮发布后观察窗守卫巡检（供故障演练或即时核验使用）。"""
    from . import deploy_guard
    with store_for("deploy-guard") as s:
        return deploy_guard.evaluate_watches(s)


@app.post("/api/playbooks/seed-pack")
def seed_playbooks_pack(_: Principal = Depends(require('agent:incident:write'))) -> dict:
    """幂等导入 20 条标准处置预案（ZebraJob 编排 + ZebraAlert 绑定）并同步排障 Skills。"""
    from . import asset_pack
    return asset_pack.seed_standard_assets()


@app.post("/api/playbooks/{playbook_id}/drill")
def drill_playbook(playbook_id: int,
                   p: Principal = Depends(require('agent:incident:write'))) -> dict:
    """对指定处置预案执行一次零写副作用的干跑演练（Dry-Run Drill）并记录演练历史。"""
    from . import asset_pack
    return asset_pack.dry_run_drill_playbook(playbook_id, actor=_actor_of(p, "drill"))


@app.get("/api/meta")
def meta(_: Principal = Depends(require('agent:read'))) -> dict:
    """给页面用的枚举/约束说明，避免前端硬编码状态机。"""
    from incidents import REQUIRED, TRANSITIONS
    return {"states": STATES,
            "transitions": {k: sorted(v) for k, v in TRANSITIONS.items()},
            "required": {k: list(v) for k, v in REQUIRED.items()}}

# ---------------- 审计回放 ----------------
@app.get("/api/audit/traces")
def audit_traces(limit: int = 20, offset: int = 0, q: str = "", status: str = "",
                 since_days: int = 7, include_empty: bool = False,
                 _: Principal = Depends(require('agent:read'))) -> dict:
    """一次调用链的清单：谁、什么时候、多少次工具调用、有没有验证失败/未结账的写。

    列表只给汇总，详情进 /api/audit/traces/{id} —— 这是「先扫一眼再决定查哪条」的用法，
    不是「把整张审计表拉到浏览器」。
    """
    with store_for() as s:
        items = s.list_traces(limit=max(1, min(limit, 100)), offset=max(0, offset),
                              q=q, status=status, since_days=max(1, min(since_days, 90)),
                              include_empty=include_empty)
    # 统一信封：前端 axios 拦截器只认 {code,message,data}，裸 JSON 会被判成空数据
    # （症状是页面「没有调用记录」但接口 200，很难看出是契约不一致）
    return {"code": 200, "message": "Success",
            "data": {"items": items, "limit": limit, "offset": offset}}


@app.get("/api/audit/traces/{trace_id}")
def audit_trace_detail(trace_id: str, _: Principal = Depends(require('agent:read'))):
    with store_for() as s:
        detail = s.trace_detail(trace_id)
    if detail is None:
        raise HTTPException(404, f"trace {trace_id} 不存在")
    return {"code": 200, "message": "Success", "data": detail}


@app.post("/api/audit/traces/{trace_id}/postmortem")
def audit_trace_postmortem(trace_id: str,
                           body: PostmortemIn | None = None,
                           authorization: str | None = Header(default=None),
                           _: Principal = Depends(require('agent:incident:write'))):
    """从一条审计回放调用链一键沉淀 RAG draft SOP 草稿。"""
    from .postmortem import create_trace_sop_draft
    token = (authorization or "").partition(" ")[2].strip()
    if not token:
        raise HTTPException(401, "Bearer token 为空")
    with store_for("postmortem") as s:
        data = create_trace_sop_draft(
            s, trace_id=trace_id, token=token,
            collection_id=body.collection_id if body else None,
        )
    return {"code": 200, "message": "Success", "data": data}

