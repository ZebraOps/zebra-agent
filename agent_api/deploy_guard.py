"""发布后观察窗守卫（Post-Deploy Guard：CICD ↔ Alert ↔ Rollback 合龙）。

设计边界（严格遵守平台 5 条红线）：
1. 配置进 platform_config（热生效）：
   - cicd.deploy.watch_window_minutes（默认 10 分钟，设 0 关闭）
   - cicd.deploy.watch_auto_approval（默认 true）
2. 发布任务进入 SUCCESS 后（排除回滚单自身，防套娃）自动开启观察窗（state='observing'）：
   - 窗口内零未静默 P0/P1 同服务告警 → 到期自动标为 'passed'（观察通过）；
   - 窗口内捕获未静默 P0/P1 告警 → 标为 'alert_triggered'，自动关联上一成功版本快照与差异摘要，
     拉起一张需人工确认的回滚审批单（agent_approval），绝不绕过人工审批直接改生产。
"""
from __future__ import annotations

import difflib
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .topology import _pg_conn

log = logging.getLogger("agent_api.deploy_guard")

_READY = False
_BG_STARTED = False


def ensure_watch_schema(conn) -> None:
    global _READY
    if _READY:
        return
    with conn.cursor() as cur:
        cur.execute(
            """CREATE TABLE IF NOT EXISTS deploy_watch_guard (
                 task_id BIGINT PRIMARY KEY,
                 project_id BIGINT,
                 env_id BIGINT,
                 service_name TEXT NOT NULL DEFAULT '',
                 env_name TEXT NOT NULL DEFAULT '',
                 cur_image_tag TEXT NOT NULL DEFAULT '',
                 prev_task_id BIGINT,
                 prev_image_tag TEXT NOT NULL DEFAULT '',
                 snapshot_diff TEXT NOT NULL DEFAULT '',
                 watch_started_at TIMESTAMPTZ NOT NULL,
                 watch_until TIMESTAMPTZ NOT NULL,
                 state TEXT NOT NULL DEFAULT 'observing',
                 trigger_alert_id BIGINT,
                 trigger_alert_name TEXT,
                 trigger_summary TEXT,
                 rollback_approval_id BIGINT,
                 checked_at TIMESTAMPTZ NOT NULL DEFAULT now()
               )"""
        )
        cur.execute(
            """INSERT INTO platform_config
                 (key, group_key, label, value, default_value, value_type, secret, description, restart_required)
               VALUES
                 ('cicd.deploy.watch_window_minutes', '发布策略', '发布后观察窗时长（分钟）', NULL, '10', 'int', false,
                  '发布任务成功后盯防同服务未静默 P0/P1 告警的观察期时长；设为 0 关闭观察窗守卫', false),
                 ('cicd.deploy.watch_auto_approval', '发布策略', '观察期告警自动建回滚审批单', NULL, 'true', 'bool', false,
                  '观察窗内捕获同服务 P0/P1 告警时，自动关联上一成功版本快照拉起人工回滚审批单（仍须人工批准才执行）', false)
               ON CONFLICT (key) DO NOTHING"""
        )
    _READY = True


def _read_watch_settings(conn) -> tuple[int, bool]:
    win_min = 10
    auto_appr = True
    with conn.cursor() as cur:
        cur.execute(
            """SELECT key, COALESCE(value, default_value)
               FROM platform_config
               WHERE key IN ('cicd.deploy.watch_window_minutes', 'cicd.deploy.watch_auto_approval')"""
        )
        for k, v in cur.fetchall():
            raw = str(v or "").strip()
            if k == "cicd.deploy.watch_window_minutes":
                try:
                    win_min = max(0, min(int(raw), 180))
                except ValueError:
                    win_min = 10
            elif k == "cicd.deploy.watch_auto_approval":
                auto_appr = raw.lower() in ("1", "true", "yes", "on")
    return win_min, auto_appr


def _snapshot_diff_summary(conn, cur_task_id: int, prev_task_id: int | None) -> str:
    if not prev_task_id:
        return "首次成功发布（无更早历史快照）"
    with conn.cursor() as cur:
        cur.execute(
            "SELECT task_id, content FROM deploy_release_snapshots WHERE task_id IN (%s, %s)",
            (cur_task_id, prev_task_id),
        )
        snaps = {int(tid): (txt or "") for tid, txt in cur.fetchall()}
    cur_yaml = snaps.get(cur_task_id, "")
    prev_yaml = snaps.get(prev_task_id, "")
    if not cur_yaml or not prev_yaml:
        return f"回退基线任务 #{prev_task_id}（未命中渲染快照原文，按镜像回滚）"
    diff_lines = [
        line
        for line in difflib.unified_diff(
            prev_yaml.splitlines(),
            cur_yaml.splitlines(),
            fromfile=f"task-{prev_task_id}",
            tofile=f"task-{cur_task_id}",
            lineterm="",
            n=1,
        )
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    ]
    if not diff_lines:
        return f"与上一版本任务 #{prev_task_id} YAML 快照无文本差异"
    preview = "\n".join(diff_lines[:16])
    if len(diff_lines) > 16:
        preview += f"\n... 共 {len(diff_lines)} 行变更"
    return preview


def evaluate_watches(store) -> dict[str, Any]:
    """扫描近期成功发布单并巡检观察窗内告警，必要时自动拉起回滚审批单。"""
    ensure_watch_schema(store._conn)
    win_min, auto_appr = _read_watch_settings(store._conn)
    if win_min <= 0:
        return {"enabled": False, "window_minutes": 0, "enrolled": 0, "triggered": 0, "passed": 0}

    now = datetime.now(timezone.utc)
    enrolled = 0
    triggered = 0
    passed = 0

    # 1. 将近期新完成的非回滚 SUCCESS 发布单纳入观察窗
    with store._conn.cursor() as cur:
        cur.execute(
            """SELECT t.id, t.project_id, t.env_id,
                      COALESCE(NULLIF(a.e_name, ''), NULLIF(t.deployment_name, ''), a.c_name, '') AS svc,
                      COALESCE(e.type, e.name, '') AS env_code,
                      COALESCE(t.image_tag, '') AS img,
                      COALESCE(t.finished_at, t.updated_at, t.created_at) AS done_at
               FROM deploy_tasks t
               LEFT JOIN applications a ON a.id = t.project_id
               LEFT JOIN environments e ON e.id = t.env_id
               LEFT JOIN deploy_watch_guard g ON g.task_id = t.id
               WHERE t.status = 'SUCCESS'
                 AND COALESCE(t.rollback_from, 0) = 0
                 AND g.task_id IS NULL
                 AND COALESCE(t.finished_at, t.updated_at, t.created_at) >= now() - (%s || ' minutes')::interval
               ORDER BY t.id DESC LIMIT 30""",
            (str(max(win_min * 3, 30)),),
        )
        candidates = cur.fetchall()

    for tid, pid, eid, svc, env_code, img, done_at in candidates:
        if not done_at:
            done_at = now
        watch_until = done_at + timedelta(minutes=win_min)
        prev_tid: int | None = None
        prev_img = ""
        with store._conn.cursor() as cur:
            cur.execute(
                """SELECT id, COALESCE(image_tag, '')
                   FROM deploy_tasks
                   WHERE project_id = %s AND env_id = %s AND status = 'SUCCESS' AND id < %s
                   ORDER BY id DESC LIMIT 1""",
                (pid, eid, tid),
            )
            prow = cur.fetchone()
            if prow:
                prev_tid, prev_img = int(prow[0]), str(prow[1] or "")
        diff_txt = _snapshot_diff_summary(store._conn, int(tid), prev_tid)
        init_state = "passed" if now >= watch_until else "observing"
        with store._conn.cursor() as cur:
            cur.execute(
                """INSERT INTO deploy_watch_guard
                     (task_id, project_id, env_id, service_name, env_name, cur_image_tag,
                      prev_task_id, prev_image_tag, snapshot_diff, watch_started_at, watch_until, state)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (task_id) DO NOTHING""",
                (
                    int(tid), pid, eid, str(svc or ""), str(env_code or ""), str(img or ""),
                    prev_tid, prev_img, diff_txt, done_at, watch_until, init_state,
                ),
            )
        enrolled += 1

    # 2. 巡检所有处于 observing 的观察窗
    with store._conn.cursor() as cur:
        cur.execute(
            """SELECT task_id, service_name, env_name, cur_image_tag,
                      prev_task_id, prev_image_tag, snapshot_diff,
                      watch_started_at, watch_until, rollback_approval_id
               FROM deploy_watch_guard
               WHERE state = 'observing'
               ORDER BY task_id ASC"""
        )
        observing_rows = cur.fetchall()

    if observing_rows:
        try:
            with _pg_conn("zebra_alert") as aconn:
                for (
                    tid, svc_name, env_name, cur_img,
                    prev_tid, prev_img, diff_txt,
                    w_start, w_until, existing_appr,
                ) in observing_rows:
                    hit = None
                    if svc_name:
                        with aconn.cursor() as acur:
                            acur.execute(
                                """SELECT id, severity, name, COALESCE(summary, '')
                                   FROM alerts
                                   WHERE status = 'firing'
                                     AND severity IN ('P0', 'P1')
                                     AND (silenced_until IS NULL OR silenced_until <= now())
                                     AND LOWER(COALESCE(service, '')) = LOWER(%s)
                                     AND last_seen_at >= %s
                                   ORDER BY CASE WHEN severity = 'P0' THEN 0 ELSE 1 END, id DESC
                                   LIMIT 1""",
                                (svc_name, w_start),
                            )
                            hit = acur.fetchone()

                    if hit:
                        aid, asev, aname, asum = int(hit[0]), str(hit[1]), str(hit[2]), str(hit[3])
                        appr_id = existing_appr
                        if auto_appr and prev_tid and not appr_id:
                            appr_args = {
                                "action": "create_rollback",
                                "params": {"id": int(prev_tid)},
                                "query": {},
                                "body": {
                                    "target": "self",
                                    "reason": f"发布任务 #{tid} 观察窗触发 {asev} 告警 #{aid} ({aname})",
                                },
                            }
                            pre_state = {
                                "guard": "post_deploy_watch",
                                "failed_watch_task_id": int(tid),
                                "service": svc_name,
                                "environment": env_name,
                                "current_image_tag": cur_img,
                                "rollback_to_task_id": int(prev_tid),
                                "rollback_to_image_tag": prev_img,
                                "trigger_alert": f"#{aid} [{asev}] {aname} — {asum}",
                                "snapshot_diff": diff_txt,
                            }
                            appr_id = store.create_approval(
                                tool="cicd_deploys",
                                action="create_rollback",
                                perm="POST /cicd/api/deploys/{id}/rollback",
                                risk="destructive",
                                args=appr_args,
                                pre_state=pre_state,
                                origin="guard",
                            )
                        with store._conn.cursor() as cur:
                            cur.execute(
                                """UPDATE deploy_watch_guard
                                   SET state = 'alert_triggered',
                                       trigger_alert_id = %s,
                                       trigger_alert_name = %s,
                                       trigger_summary = %s,
                                       rollback_approval_id = %s,
                                       checked_at = now()
                                   WHERE task_id = %s""",
                                (aid, f"[{asev}] {aname}", asum[:300], appr_id, int(tid)),
                            )
                        triggered += 1
                    elif now >= w_until:
                        with store._conn.cursor() as cur:
                            cur.execute(
                                "UPDATE deploy_watch_guard SET state = 'passed', checked_at = now() WHERE task_id = %s",
                                (int(tid),),
                            )
                        passed += 1
                    else:
                        with store._conn.cursor() as cur:
                            cur.execute(
                                "UPDATE deploy_watch_guard SET checked_at = now() WHERE task_id = %s",
                                (int(tid),),
                            )
        except Exception as exc:  # noqa: BLE001
            log.warning("巡检发布观察窗告警异常：%s", exc)

    return {
        "enabled": True,
        "window_minutes": win_min,
        "auto_approval": auto_appr,
        "enrolled": enrolled,
        "triggered": triggered,
        "passed": passed,
    }


def list_watches(store, task_ids: list[int] | None = None, limit: int = 50) -> list[dict[str, Any]]:
    ensure_watch_schema(store._conn)
    with store._conn.cursor() as cur:
        if task_ids:
            cur.execute(
                """SELECT task_id, service_name, env_name, cur_image_tag,
                          prev_task_id, prev_image_tag, snapshot_diff,
                          watch_started_at, watch_until, state,
                          trigger_alert_id, trigger_alert_name, trigger_summary,
                          rollback_approval_id, checked_at
                   FROM deploy_watch_guard
                   WHERE task_id = ANY(%s)
                   ORDER BY task_id DESC""",
                (task_ids,),
            )
        else:
            cur.execute(
                """SELECT task_id, service_name, env_name, cur_image_tag,
                          prev_task_id, prev_image_tag, snapshot_diff,
                          watch_started_at, watch_until, state,
                          trigger_alert_id, trigger_alert_name, trigger_summary,
                          rollback_approval_id, checked_at
                   FROM deploy_watch_guard
                   ORDER BY task_id DESC LIMIT %s""",
                (limit,),
            )
        cols = [d[0] for d in cur.description]
        out = []
        for row in cur.fetchall():
            item = dict(zip(cols, row))
            for tk in ("watch_started_at", "watch_until", "checked_at"):
                if item.get(tk) is not None and hasattr(item[tk], "isoformat"):
                    item[tk] = item[tk].isoformat()
            out.append(item)
        return out


def start_background_watcher(audit_log: Path, store_cls) -> None:
    global _BG_STARTED
    if _BG_STARTED:
        return
    _BG_STARTED = True

    def _loop() -> None:
        while True:
            try:
                with store_cls(audit_log, actor="deploy-guard") as s:
                    if s.available:
                        evaluate_watches(s)
            except Exception as exc:  # noqa: BLE001
                log.debug("deploy_guard tick error: %s", exc)
            time.sleep(20)

    t = threading.Thread(target=_loop, name="deploy-watch-guard", daemon=True)
    t.start()
