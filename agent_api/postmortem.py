"""告警聚合事件 ↔ AI 协同事件升级，以及故障闭环反向沉淀 RAG draft 复盘草稿。"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

from fastapi import HTTPException

from .topology import _pg_conn


SEV_FROM_ALERT = {"P0": "critical", "P1": "high", "P2": "medium"}
SEV_TO_RAG = {"critical": "P0", "high": "P1", "medium": "P2", "low": "P3"}


def promote_from_alert(
    store,
    incidents_cls,
    *,
    who: str,
    alert_incident_id: int | None = None,
    alert_id: int | None = None,
    title_override: str | None = None,
) -> dict[str, Any]:
    """从 ZebraAlert 聚合事件簇或单条告警升级创建（或复用已开启的）agent_incident。"""
    from incidents import ensure_extra_columns

    ensure_extra_columns(store._conn)

    if not alert_incident_id and not alert_id:
        raise HTTPException(400, "alert_incident_id 与 alert_id 至少提供一项")

    # 1. 幂等查重：同一告警簇或源告警若已有未关闭的协同事件，直接复用
    with store._conn.cursor() as cur:
        if alert_incident_id:
            cur.execute(
                """SELECT id, state FROM agent_incident
                   WHERE alert_incident_id = %s AND state NOT IN ('closed', 'aborted')
                   ORDER BY id DESC LIMIT 1""",
                (alert_incident_id,),
            )
            existing = cur.fetchone()
            if existing:
                return {"id": int(existing[0]), "state": existing[1], "reused": True}
        if alert_id:
            cur.execute(
                """SELECT id, state FROM agent_incident
                   WHERE source_alert_id = %s AND state NOT IN ('closed', 'aborted')
                   ORDER BY id DESC LIMIT 1""",
                (alert_id,),
            )
            existing = cur.fetchone()
            if existing:
                return {"id": int(existing[0]), "state": existing[1], "reused": True}

    # 2. 从 zebra_alert 读取真实告警簇或单条告警上下文
    title = (title_override or "").strip()
    sev = "high"
    service = ""
    env_name = ""
    symptom_lines: list[str] = []

    try:
        with _pg_conn("zebra_alert") as aconn, aconn.cursor() as acur:
            if alert_incident_id:
                acur.execute(
                    """SELECT title, severity, service, environment, alert_count, open_count
                       FROM alert_incidents WHERE id = %s""",
                    (alert_incident_id,),
                )
                inc_row = acur.fetchone()
                if not inc_row:
                    raise HTTPException(404, f"告警聚合事件 #{alert_incident_id} 不存在")
                ititle, isev, isvc, ienv, acnt, ocnt = inc_row
                title = title or f"[告警事件 #{alert_incident_id}] {ititle}"
                sev = SEV_FROM_ALERT.get(str(isev or "P1").upper(), "high")
                service = str(isvc or "")
                env_name = str(ienv or "")
                symptom_lines.append(
                    f"来源：ZebraAlert 聚合事件 #{alert_incident_id}（服务 {service or '未知'}/{env_name or '未知'}，"
                    f"共 {acnt} 条信号，未恢复 {ocnt} 条）"
                )
                acur.execute(
                    """SELECT id, severity, name, status, summary, related_topology
                       FROM alerts WHERE incident_id = %s ORDER BY id DESC LIMIT 8""",
                    (alert_incident_id,),
                )
                members = acur.fetchall()
                topo_note = ""
                for mid, msev, mname, mst, msum, mtopo in members:
                    symptom_lines.append(f"- [#{mid} {msev} {mst}] {mname}：{msum or '无摘要'}")
                    if not topo_note and isinstance(mtopo, dict) and mtopo.get("affected"):
                        symptom_lines_topo = "、".join(str(x) for x in (mtopo.get("affected") or [])[:6])
                        topo_note = f"拓扑波及上游：{symptom_lines_topo}"
                if topo_note:
                    symptom_lines.append(topo_note)
            elif alert_id:
                acur.execute(
                    """SELECT name, severity, status, service, environment, summary,
                              repeat_count, related_topology, incident_id
                       FROM alerts WHERE id = %s""",
                    (alert_id,),
                )
                arow = acur.fetchone()
                if not arow:
                    raise HTTPException(404, f"告警 #{alert_id} 不存在")
                aname, asev, ast, asvc, aenv, asum, rep, atopo, linked_inc = arow
                if linked_inc and not alert_incident_id:
                    alert_incident_id = int(linked_inc)
                title = title or f"[告警 #{alert_id}] {aname} ({asvc or 'unknown'})"
                sev = SEV_FROM_ALERT.get(str(asev or "P1").upper(), "high")
                service = str(asvc or "")
                env_name = str(aenv or "")
                symptom_lines.append(
                    f"来源：ZebraAlert 告警 #{alert_id}（级别 {asev}，状态 {ast}，服务 {service or '未知'}/{env_name or '未知'}，累计触发 {rep} 次）"
                )
                if asum:
                    symptom_lines.append(f"告警摘要：{asum}")
                if isinstance(atopo, dict) and atopo.get("affected"):
                    aff = "、".join(str(x) for x in (atopo.get("affected") or [])[:6])
                    symptom_lines.append(f"拓扑波及面：{aff}")
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        if not title:
            raise HTTPException(502, f"读取告警上下文失败：{exc}") from exc

    # 3. 补充近 6 小时同名服务的发布变更快照（来自 zebra_cicd）
    if service:
        try:
            with store._conn.cursor() as cur:
                cur.execute(
                    """SELECT dt.id, a.e_name, dt.status, dt.image_tag, dt.created_at
                       FROM deploy_tasks dt
                       JOIN applications a ON a.id = dt.project_id
                       WHERE dt.created_at >= now() - INTERVAL '6 hours'
                         AND (LOWER(a.e_name) = LOWER(%s) OR LOWER(a.c_name) = LOWER(%s))
                       ORDER BY dt.id DESC LIMIT 3""",
                    (service, service),
                )
                deploys = cur.fetchall()
                if deploys:
                    d_text = "；".join(
                        f"任务#{d[0]} {d[1]} tag={d[3] or '-'} status={d[2]}" for d in deploys
                    )
                    symptom_lines.append(f"近 6h 关联发布：{d_text}")
        except Exception:  # noqa: BLE001
            pass

    symptom = "\n".join(symptom_lines) or title
    inc = incidents_cls(store)
    iid = inc.create(title=title[:180], actor=who, severity=sev, symptom=symptom, origin="human")
    with store._conn.cursor() as cur:
        cur.execute(
            "UPDATE agent_incident SET alert_incident_id = %s, source_alert_id = %s WHERE id = %s",
            (alert_incident_id, alert_id, iid),
        )
    return {"id": iid, "state": "observe", "reused": False}


def _gw_json(method: str, path: str, token: str, body: dict | None = None) -> dict[str, Any]:
    gw = os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121").rstrip("/")
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(f"{gw}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="ignore")
        try:
            parsed = json.loads(raw)
            msg = parsed.get("message") or parsed.get("detail") or raw
        except Exception:  # noqa: BLE001
            msg = raw or str(exc)
        raise HTTPException(exc.code, f"调用知识库接口失败（HTTP {exc.code}）：{msg}") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"调用网关知识库接口异常：{exc}") from exc


def _resolve_collection_id(token: str, preferred_id: int | None) -> int:
    if preferred_id:
        return preferred_id
    res = _gw_json("GET", "/rag/collections?page=1&size=50", token)
    records = ((res.get("data") or {}).get("records") if isinstance(res.get("data"), dict) else res.get("data")) or []
    if not isinstance(records, list) or not records:
        raise HTTPException(400, "当前账号没有可写入的知识库集合，请先在「知识库 → 集合管理」创建或授权集合")
    for col in records:
        if str(col.get("name") or "").lower() in ("ops-sop", "sop", "postmortem"):
            return int(col["collection_id"])
    return int(records[0]["collection_id"])


def create_incident_postmortem_draft(
    store,
    incidents_cls,
    *,
    incident_id: int,
    token: str,
    collection_id: int | None = None,
) -> dict[str, Any]:
    """根据已处置事件（含时间线、审批 diff 与 Verify 证据）生成 RAG draft 复盘草稿。"""
    from incidents import ensure_extra_columns

    ensure_extra_columns(store._conn)
    inc = incidents_cls(store)
    row = inc.get(incident_id)
    if not row:
        raise HTTPException(404, f"事件 #{incident_id} 不存在")
    if row.get("postmortem_doc_id"):
        return {
            "doc_id": int(row["postmortem_doc_id"]),
            "status": "draft",
            "reused": True,
            "title": f"故障复盘 #{incident_id}：{row['title']}",
        }

    timeline = inc.timeline(incident_id)
    calls: list[dict[str, Any]] = []
    approval_row: dict[str, Any] | None = None
    if row.get("approval_id"):
        approval_row = store.get_approval(int(row["approval_id"]))
        with store._conn.cursor() as cur:
            cur.execute(
                """SELECT id, tool, perm, risk, args, approved_by, verify_status, duration_ms, created_at
                   FROM agent_tool_call WHERE approval_id = %s ORDER BY id""",
                (row["approval_id"],),
            )
            cols = [c[0] for c in cur.description]
            calls = [dict(zip(cols, r)) for r in cur.fetchall()]

    cid = _resolve_collection_id(token, collection_id)
    rag_sev = SEV_TO_RAG.get(str(row.get("severity") or "medium"), "P2")
    created_str = str(row.get("created_at") or "")[:19]
    closed_str = str(row.get("closed_at") or time.strftime("%Y-%m-%d %H:%M:%S"))[:19]

    plan_obj = row.get("plan")
    if isinstance(plan_obj, dict) and isinstance(plan_obj.get("steps"), list):
        plan_md = "\n".join(f"{idx + 1}. {s}" for idx, s in enumerate(plan_obj["steps"]))
    elif plan_obj:
        plan_md = f"```json\n{json.dumps(plan_obj, ensure_ascii=False, indent=2)}\n```"
    else:
        plan_md = "（未记录结构化步骤）"

    tl_lines = [
        f"- `{str(e.get('ts') or '')[:19]}` **{e.get('from_state') or 'start'} → {e.get('to_state')}** "
        f"（操作人：`{e.get('actor') or '-'}`）：{e.get('note') or '-'}"
        for e in timeline
    ] or ["- 无时间线记录"]

    change_lines: list[str] = []
    if approval_row:
        change_lines.append(
            f"- **审批单 #{approval_row['id']}**：`{approval_row['tool']}.{approval_row['action']}` "
            f"（风险 `{approval_row['risk']}`，申请人 `{approval_row.get('requested_by') or '-'}`，"
            f"批准人 `{approval_row.get('decided_by') or '-'}`，状态 `{approval_row['status']}`）"
        )
        if approval_row.get("pre_state"):
            pre_json = json.dumps(approval_row["pre_state"], ensure_ascii=False)[:600]
            change_lines.append(f"- **变更前快照 (pre_state)**：`{pre_json}`")
    for c in calls:
        change_lines.append(
            f"- **工具执行 #{c['id']}**：`{c['tool']}` · 风险 `{c['risk']}` · "
            f"Verify 结果 **`{c.get('verify_status') or 'n/a'}`** · 耗时 `{int(c.get('duration_ms') or 0)}ms`"
        )
    if not change_lines:
        change_lines.append("- 本事件未执行受控写操作（纯观测/人工恢复）。")

    verify_obj = row.get("verify_result")
    verify_md = (
        f"```json\n{json.dumps(verify_obj, ensure_ascii=False, indent=2)}\n```"
        if verify_obj
        else "无独立验证 JSON 记录。"
    )

    doc_title = f"[故障复盘 #{incident_id}] {row['title']}"[:190]
    md = "\n\n".join([
        f"## 1. 故障现象与背景\n\n- **事件编号**：`#{incident_id}`（当前状态：`{row['state']}`，级别：`{rag_sev}`）\n"
        f"- **发生时间**：`{created_str}` ～ `{closed_str}`\n- **主导人员**：`{row.get('actor') or '-'}`\n\n"
        f"### 初始症状快照\n\n{row.get('symptom') or '—'}",
        f"## 2. 根因假设与处置方案\n\n### 根因假设\n\n{row.get('hypothesis') or '（待补充根因结论）'}\n\n"
        f"### 处置步骤\n\n{plan_md}",
        "## 3. 全链路处置时间线\n\n" + "\n".join(tl_lines),
        "## 4. 受控变更与 Verify 验证证据\n\n" + "\n".join(change_lines) + f"\n\n### 验证结论\n\n{verify_md}",
        "## 5. 防复发与标准排查 SOP（待审阅补充）\n\n"
        "- [ ] 核查监控告警阈值与静默策略是否合理\n"
        "- [ ] 补充自动化处置预案（Playbook）或 Verify 强断言\n"
        "- [ ] 审阅无误后在知识库将本文档从 `draft` 切换为 `published` 以供小马在线召回",
    ])

    payload = {
        "title": doc_title,
        "content": md,
        "doc_type": "incident",
        "status": "draft",
        "severity": rag_sev,
        "tags": ["postmortem", f"incident-{incident_id}", "auto-draft"],
        "collection_id": cid,
    }
    res = _gw_json("POST", "/rag/documents", token, payload)
    doc_data = res.get("data") or {}
    doc_id = doc_data.get("doc_id")
    if not doc_id:
        raise HTTPException(502, f"知识库未返回 doc_id：{res}")

    with store._conn.cursor() as cur:
        cur.execute("UPDATE agent_incident SET postmortem_doc_id = %s WHERE id = %s", (int(doc_id), incident_id))
    return {"doc_id": int(doc_id), "collection_id": cid, "status": "draft", "reused": False, "title": doc_title}


def create_trace_sop_draft(
    store,
    *,
    trace_id: str,
    token: str,
    collection_id: int | None = None,
) -> dict[str, Any]:
    """从审计回放的一条完整 AI 处置链路（trace_id）一键生成 RAG draft SOP 草稿。"""
    detail = store.trace_detail(trace_id)
    if detail is None:
        raise HTTPException(404, f"调用链 {trace_id} 不存在")

    trace = detail.get("trace") or {}
    calls = detail.get("calls") or []
    approvals = detail.get("approvals") or []
    cid = _resolve_collection_id(token, collection_id)

    goal = str(trace.get("goal") or f"调用链 {trace_id}").strip().splitlines()[0][:120]
    doc_title = f"[排障 SOP 草稿] {goal} ({trace_id})"[:190]

    call_lines = []
    for idx, c in enumerate(calls, 1):
        args_obj = c.get("args") if isinstance(c.get("args"), dict) else {}
        act = args_obj.get("action") or "-"
        call_lines.append(
            f"{idx}. **`{c.get('tool')}.{act}`**（风险：`{c.get('risk')}`，dry_run：`{c.get('dry_run')}`，"
            f"验证：`{c.get('verify_status') or 'n/a'}`，耗时：`{c.get('duration_ms') or 0}ms`）"
        )
    if not call_lines:
        call_lines.append("1. 本调用链未包含工具调用步骤。")

    appr_lines = [
        f"- 审批单 `#{a.get('id')}`：`{a.get('tool')}.{a.get('action')}` → `{a.get('status')}` "
        f"（申请人 `{a.get('requested_by') or '-'}`，审批人 `{a.get('decided_by') or '-'}`）"
        for a in approvals
    ] or ["- 纯只读排查链路，无写操作审批单。"]

    md = "\n\n".join([
        f"## 1. 适用场景与触发问题\n\n- **来源审计链**：`{trace_id}`（执行身份：`{trace.get('agent_identity') or '-'}`）\n"
        f"- **原始排障目标**：\n\n{trace.get('goal') or '—'}",
        "## 2. 实测工具排查与处置序列\n\n" + "\n".join(call_lines),
        "## 3. 人工审批与 Verify 验证记录\n\n" + "\n".join(appr_lines),
        "## 4. 标准化作业要点（审阅定稿区）\n\n"
        "- 请核对上述步骤中的实例 ID / 命名空间并替换为通用参数说明；\n"
        "- 审核无误后将文档状态由 `draft` 发布为 `published`，小马在后续同类故障排查中即可自动引用本 SOP。",
    ])

    payload = {
        "title": doc_title,
        "content": md,
        "doc_type": "sop",
        "status": "draft",
        "severity": "P2",
        "tags": ["sop-draft", f"trace-{trace_id}"],
        "collection_id": cid,
    }
    res = _gw_json("POST", "/rag/documents", token, payload)
    doc_data = res.get("data") or {}
    doc_id = doc_data.get("doc_id")
    if not doc_id:
        raise HTTPException(502, f"知识库未返回 doc_id：{res}")
    return {"doc_id": int(doc_id), "collection_id": cid, "status": "draft", "title": doc_title}
