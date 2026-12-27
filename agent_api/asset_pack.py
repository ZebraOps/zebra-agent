"""开箱即用「20+ 标准处置预案与智能排障技能资产包」+ 预案干跑演练（Dry-Run Drill）。

设计原则：
1. 资产全部幂等写入（ZebraJob jobs + ZebraAlert alert_playbooks + ZebraAgent skills），
   重复点击「导入标准资产包」或重复跑脚本不会造重复脏数据。
2. 干跑演练（Dry-Run Drill）：
   - 只对编排中的只读 GET 探针做真实无害连通性核验；
   - 遇到写操作（POST/PUT/PATCH/DELETE）与人工审批（approval）节点一律走沙盒模拟，
     **绝不触发真实生产写变更、绝不外发飞书轰炸**，并把演练回执记入 alert_playbook_runs (status='drilled')。
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

from fastapi import HTTPException

from .topology import _pg_conn

# 20 条高频标准预案（每条包含配套 ZebraJob 多步编排任务 + ZebraAlert 触发绑定规则）
STANDARD_PACK: list[dict[str, Any]] = [
    {
        "playbook_name": "std-01-pod-crashloop-triage",
        "match": {"severity": ["P0", "P1"], "name_contains": "CrashLoop"},
        "cooldown_minutes": 30,
        "job": {
            "name": "rb-01-pod-crashloop-triage",
            "severity": "P1",
            "steps": [
                {"name": "1-并行采集集群与告警快照", "type": "http", "group": "snap", "method": "GET", "target": "http://127.0.0.1:4123/health"},
                {"name": "2-核查同服务近期活跃告警", "type": "http", "group": "snap", "method": "GET", "target": "http://127.0.0.1:4127/alert/api/alerts?status=firing"},
                {"name": "3-人工审批滚动重启工作负载", "type": "approval", "prompt": "已采集 CrashLoop 现场快照，是否批准对目标工作负载执行滚动重启？"},
                {"name": "4-重启后探活复验", "type": "http", "method": "GET", "target": "http://127.0.0.1:4123/health", "verify": {"url": "http://127.0.0.1:4123/health", "expect_status": 200}},
            ],
        },
    },
    {
        "playbook_name": "std-02-pod-oomkilled-guard",
        "match": {"severity": ["P0", "P1"], "name_contains": "OOM"},
        "cooldown_minutes": 30,
        "job": {
            "name": "rb-02-pod-oomkilled-guard",
            "severity": "P1",
            "steps": [
                {"name": "1-采集工作负载内存状态", "type": "http", "method": "GET", "target": "http://127.0.0.1:4123/health"},
                {"name": "2-人工确认内存配额上调方案", "type": "approval", "prompt": "检测到 OOMKilled，请确认已核对内存泄漏风险并批准调整配额/重启"},
                {"name": "3-复验服务健康状态", "type": "http", "method": "GET", "target": "http://127.0.0.1:4121/health"},
            ],
        },
    },
    {
        "playbook_name": "std-03-host-disk-low-cleanup",
        "match": {"severity": ["P0", "P1", "P2"], "name_contains": "DiskLow"},
        "cooldown_minutes": 60,
        "job": {
            "name": "rb-03-host-disk-low-cleanup",
            "severity": "P1",
            "steps": [
                {"name": "1-检查告警与历史日志规模", "type": "http", "method": "GET", "target": "http://127.0.0.1:4127/alert/api/stats"},
                {"name": "2-人工批准清理 30 天前过期历史记录", "type": "approval", "prompt": "磁盘剩余低于 10%，确认执行 30 天过期告警与运行日志归档清理？"},
                {"name": "3-执行告警历史生命周期归档", "type": "http", "method": "POST", "target": "http://127.0.0.1:4127/alert/api/maintenance/prune?days=30"},
            ],
        },
    },
    {
        "playbook_name": "std-04-gateway-5xx-spike-guard",
        "match": {"severity": ["P0", "P1"], "name_contains": "HighErrorRate"},
        "cooldown_minutes": 15,
        "job": {
            "name": "rb-04-gateway-5xx-spike-guard",
            "severity": "P0",
            "steps": [
                {"name": "1-并行核查网关与控制面存活", "type": "http", "group": "gwcheck", "method": "GET", "target": "http://127.0.0.1:4121/health"},
                {"name": "2-拉取发布观察窗守卫状态", "type": "http", "group": "gwcheck", "method": "GET", "target": "http://127.0.0.1:4125/health"},
                {"name": "3-人工确认是否执行版本回退", "type": "approval", "prompt": "网关 5xx 超过 5%，请核对观察窗关联发布单并确认是否回滚至上一稳定快照"},
                {"name": "4-回退后网关健康复验", "type": "http", "method": "GET", "target": "http://127.0.0.1:4121/health"},
            ],
        },
    },
    {
        "playbook_name": "std-05-slo-burn-fast-mitigation",
        "match": {"severity": ["P0", "P1"], "name_contains": "ErrorBudgetBurn"},
        "cooldown_minutes": 20,
        "job": {
            "name": "rb-05-slo-burn-fast-mitigation",
            "severity": "P0",
            "steps": [
                {"name": "1-并行探活五大上游微服务", "type": "http", "group": "slo", "method": "GET", "target": "http://127.0.0.1:4122/health"},
                {"name": "2-探活发布中心服务", "type": "http", "group": "slo", "method": "GET", "target": "http://127.0.0.1:4123/health"},
                {"name": "3-探活知识库服务", "type": "http", "group": "slo", "method": "GET", "target": "http://127.0.0.1:4124/health"},
                {"name": "4-人工止血决策会签", "type": "approval", "prompt": "SLO 错误预算快速燃烧（>14.4x），请确认冻结非紧急发布并执行止血方案"},
            ],
        },
    },
    {
        "playbook_name": "std-06-postgres-conn-high",
        "match": {"severity": ["P0", "P1"], "name_contains": "PostgresConnectionsHigh"},
        "cooldown_minutes": 20,
        "job": {
            "name": "rb-06-postgres-conn-high",
            "severity": "P1",
            "steps": [
                {"name": "1-检查调度器并发任务状态", "type": "http", "method": "GET", "target": "http://127.0.0.1:4128/job/api/status"},
                {"name": "2-检查控制面数据库连接健康", "type": "http", "method": "GET", "target": "http://127.0.0.1:4125/health"},
                {"name": "3-人工确认限流与空闲会话回收", "type": "approval", "prompt": "PostgreSQL 连接占用超 80%，确认暂停低优跑批并清理长空闲连接？"},
            ],
        },
    },
    {
        "playbook_name": "std-07-redis-queue-diagnose",
        "match": {"severity": ["P0", "P1"], "name_contains": "RedisDown"},
        "cooldown_minutes": 15,
        "job": {
            "name": "rb-07-redis-queue-diagnose",
            "severity": "P0",
            "steps": [
                {"name": "1-探活 CICD 异步队列消费者", "type": "http", "method": "GET", "target": "http://127.0.0.1:4123/health", "retries": 2, "retry_backoff_s": 5},
                {"name": "2-人工确认重启或切换 Redis 实例", "type": "approval", "prompt": "Redis 探活失败，影响发布队列消费，请确认恢复操作"},
            ],
        },
    },
    {
        "playbook_name": "std-08-tls-cert-expiry-check",
        "match": {"severity": ["P1", "P2"], "name_contains": "CertExpir"},
        "cooldown_minutes": 360,
        "job": {
            "name": "rb-08-tls-cert-expiry-check",
            "severity": "P2",
            "steps": [
                {"name": "1-核验全部主动探针拨测状态", "type": "http", "method": "GET", "target": "http://127.0.0.1:4127/alert/api/probes"},
                {"name": "2-人工确认证书续签与边缘重载", "type": "approval", "prompt": "TLS 证书临近到期，请确认新证书已就绪并批准重载边缘网关"},
            ],
        },
    },
    {
        "playbook_name": "std-09-collector-down-triage",
        "match": {"severity": ["P1", "P2"], "name_contains": "CollectorDown"},
        "cooldown_minutes": 30,
        "job": {
            "name": "rb-09-collector-down-triage",
            "severity": "P2",
            "steps": [
                {"name": "1-核验时序库 VictoriaMetrics 健康", "type": "http", "group": "mon", "method": "GET", "target": "http://127.0.0.1:8428/health"},
                {"name": "2-核验规则引擎 vmalert 健康", "type": "http", "group": "mon", "method": "GET", "target": "http://127.0.0.1:8880/health"},
            ],
        },
    },
    {
        "playbook_name": "std-10-container-restarting-triage",
        "match": {"severity": ["P1", "P2"], "name_contains": "ContainerRestarting"},
        "cooldown_minutes": 30,
        "job": {
            "name": "rb-10-container-restarting-triage",
            "severity": "P1",
            "steps": [
                {"name": "1-采集当前活跃容器类告警", "type": "http", "method": "GET", "target": "http://127.0.0.1:4127/alert/api/alerts?status=firing"},
                {"name": "2-核查噪声翻转频次是否进抖动抑制", "type": "http", "method": "GET", "target": "http://127.0.0.1:4127/alert/api/noise?hours=24"},
            ],
        },
    },
    {
        "playbook_name": "std-11-host-memory-high-guard",
        "match": {"severity": ["P0", "P1"], "name_contains": "HostMemoryHigh"},
        "cooldown_minutes": 30,
        "job": {
            "name": "rb-11-host-memory-high-guard",
            "severity": "P1",
            "steps": [
                {"name": "1-并行快照核心组件响应时延", "type": "http", "group": "mem", "method": "GET", "target": "http://127.0.0.1:4121/health"},
                {"name": "2-快照小马与控制面响应状态", "type": "http", "group": "mem", "method": "GET", "target": "http://127.0.0.1:4126/health"},
                {"name": "3-人工确认低优容器限流或摘流", "type": "approval", "prompt": "宿主机内存高于 92%，请确认是否暂停非核心演练容器释放内存"},
            ],
        },
    },
    {
        "playbook_name": "std-12-deploy-failure-rate-spike",
        "match": {"severity": ["P1", "P2"], "name_contains": "DeployFailureRate"},
        "cooldown_minutes": 30,
        "job": {
            "name": "rb-12-deploy-failure-rate-spike",
            "severity": "P1",
            "steps": [
                {"name": "1-探活 CICD 构建与部署服务", "type": "http", "method": "GET", "target": "http://127.0.0.1:4123/health"},
                {"name": "2-人工确认是否暂停批量发布队列", "type": "approval", "prompt": "近 1 小时发布失败率超 30%，请确认镜像仓库/Jenkins 状态并决定是否冻结批次"},
            ],
        },
    },
    {
        "playbook_name": "std-13-rag-refusal-spike-check",
        "match": {"severity": ["P1", "P2"], "name_contains": "RagRefusalSpike"},
        "cooldown_minutes": 30,
        "job": {
            "name": "rb-13-rag-refusal-spike-check",
            "severity": "P2",
            "steps": [
                {"name": "1-检查 ZebraRAG 服务健康与配置版本", "type": "http", "method": "GET", "target": "http://127.0.0.1:4124/health"},
                {"name": "2-检查控制面检索阈值配置状态", "type": "http", "method": "GET", "target": "http://127.0.0.1:4125/health"},
            ],
        },
    },
    {
        "playbook_name": "std-14-rag-slow-latency-check",
        "match": {"severity": ["P1", "P2"], "name_contains": "RagSlow"},
        "cooldown_minutes": 30,
        "job": {
            "name": "rb-14-rag-slow-latency-check",
            "severity": "P2",
            "steps": [
                {"name": "1-探活知识库服务响应耗时", "type": "http", "method": "GET", "target": "http://127.0.0.1:4124/health", "retries": 1},
                {"name": "2-探活小马模型网关状态", "type": "http", "method": "GET", "target": "http://127.0.0.1:4126/health"},
            ],
        },
    },
    {
        "playbook_name": "std-15-alert-ingest-stalled-selfcheck",
        "match": {"severity": ["P1", "P2"], "name_contains": "AlertIngestStalled"},
        "cooldown_minutes": 30,
        "job": {
            "name": "rb-15-alert-ingest-stalled-selfcheck",
            "severity": "P1",
            "steps": [
                {"name": "1-并行核查 vmalert 规则评估器", "type": "http", "group": "ing", "method": "GET", "target": "http://127.0.0.1:8880/health"},
                {"name": "2-核查 ZebraAlert 入站健康度", "type": "http", "group": "ing", "method": "GET", "target": "http://127.0.0.1:4127/health"},
                {"name": "3-核查通知通道健康状态", "type": "http", "method": "GET", "target": "http://127.0.0.1:4127/alert/api/channels/health"},
            ],
        },
    },
    {
        "playbook_name": "std-16-verify-coverage-drop-audit",
        "match": {"severity": ["P1", "P2"], "name_contains": "VerifyCoverageDrop"},
        "cooldown_minutes": 120,
        "job": {
            "name": "rb-16-verify-coverage-drop-audit",
            "severity": "P2",
            "steps": [
                {"name": "1-检查控制面未验证写操作对账状态", "type": "http", "method": "GET", "target": "http://127.0.0.1:4125/health"},
                {"name": "2-检查能力注册表工具同步状态", "type": "http", "method": "GET", "target": "http://127.0.0.1:4126/health"},
            ],
        },
    },
    {
        "playbook_name": "std-17-approval-overdue-escalation",
        "match": {"severity": ["P1", "P2"], "name_contains": "ApprovalOverdue"},
        "cooldown_minutes": 30,
        "job": {
            "name": "rb-17-approval-overdue-escalation",
            "severity": "P1",
            "steps": [
                {"name": "1-查询当前在岗值班工程师", "type": "http", "group": "appr", "method": "GET", "target": "http://127.0.0.1:4127/alert/api/oncall"},
                {"name": "2-查询待处理编排审批队列", "type": "http", "group": "appr", "method": "GET", "target": "http://127.0.0.1:4128/job/api/approvals?status=pending"},
            ],
        },
    },
    {
        "playbook_name": "std-18-active-probe-failed-recheck",
        "match": {"severity": ["P0", "P1"], "name_contains": "Probe"},
        "cooldown_minutes": 15,
        "job": {
            "name": "rb-18-active-probe-failed-recheck",
            "severity": "P1",
            "steps": [
                {"name": "1-拉取全部主动探针连续失败计数", "type": "http", "method": "GET", "target": "http://127.0.0.1:4127/alert/api/probes"},
                {"name": "2-拉取同服务聚合事件簇", "type": "http", "method": "GET", "target": "http://127.0.0.1:4127/alert/api/incidents?status=open"},
            ],
        },
    },
    {
        "playbook_name": "std-19-service-down-emergency",
        "match": {"severity": ["P0", "P1"], "name_contains": "ServiceDown"},
        "cooldown_minutes": 15,
        "job": {
            "name": "rb-19-service-down-emergency",
            "severity": "P0",
            "steps": [
                {"name": "1-并行核查网关入口存活", "type": "http", "group": "emerg", "method": "GET", "target": "http://127.0.0.1:4121/health"},
                {"name": "2-核查 RBAC 鉴权中心存活", "type": "http", "group": "emerg", "method": "GET", "target": "http://127.0.0.1:4122/health"},
                {"name": "3-人工批准紧急拉起或摘除故障实例", "type": "approval", "prompt": "检测到核心服务 ServiceDown 持续超 2 分钟，请确认应急恢复操作"},
            ],
        },
    },
    {
        "playbook_name": "std-20-high-latency-p95-triage",
        "match": {"severity": ["P1", "P2"], "name_contains": "HighLatency"},
        "cooldown_minutes": 30,
        "job": {
            "name": "rb-20-high-latency-p95-triage",
            "severity": "P2",
            "steps": [
                {"name": "1-核查网关与下游健康响应延迟", "type": "http", "group": "lat", "method": "GET", "target": "http://127.0.0.1:4121/health"},
                {"name": "2-核查近期进行中聚合故障事件", "type": "http", "group": "lat", "method": "GET", "target": "http://127.0.0.1:4127/alert/api/incidents?status=open"},
            ],
        },
    },
]

_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


def _render_vars(val: Any, ctx: dict[str, Any]) -> Any:
    if isinstance(val, str):
        return _VAR_RE.sub(lambda m: str(ctx.get(m.group(1), "")), val)
    if isinstance(val, dict):
        return {k: _render_vars(v, ctx) for k, v in val.items()}
    if isinstance(val, list):
        return [_render_vars(x, ctx) for x in val]
    return val


def seed_standard_assets() -> dict[str, Any]:
    """幂等导入 20 条标准预案（ZebraJob 任务 + ZebraAlert 绑定）并同步排障 Skills。"""
    from assistant import capability

    skills_synced = capability.sync_skills()
    jobs_created = 0
    jobs_existing = 0
    playbooks_created = 0
    playbooks_existing = 0

    with _pg_conn("zebra_job") as jconn, jconn.cursor() as jcur:
        jcur.execute("SELECT name FROM jobs")
        existing_jobs = {str(r[0]) for r in jcur.fetchall()}
        for item in STANDARD_PACK:
            j = item["job"]
            if j["name"] in existing_jobs:
                jobs_existing += 1
                continue
            jcur.execute(
                """INSERT INTO jobs
                     (name, kind, cron, interval_s, timezone, target_type, target, method,
                      headers, body, steps, timeout_s, max_retries, retry_backoff_s,
                      concurrency, misfire_policy, severity, notify_alert, enabled, owner)
                   VALUES
                     (%s, 'once', '', 60, 'Asia/Shanghai', 'http', '', 'POST',
                      '{}'::jsonb, '{}'::jsonb, %s::jsonb, 60, 0, 30,
                      'forbid', 'skip', %s, true, true, 'std-pack')""",
                (j["name"], json.dumps(j["steps"], ensure_ascii=False), j.get("severity", "P1")),
            )
            existing_jobs.add(j["name"])
            jobs_created += 1

    with _pg_conn("zebra_alert") as aconn, aconn.cursor() as acur:
        acur.execute("SELECT name FROM alert_playbooks")
        existing_pbs = {str(r[0]) for r in acur.fetchall()}
        for item in STANDARD_PACK:
            pname = item["playbook_name"]
            if pname in existing_pbs:
                playbooks_existing += 1
                continue
            acur.execute(
                """INSERT INTO alert_playbooks (name, match, job_name, cooldown_minutes, enabled)
                   VALUES (%s, %s::jsonb, %s, %s, true)""",
                (
                    pname,
                    json.dumps(item["match"], ensure_ascii=False),
                    item["job"]["name"],
                    int(item.get("cooldown_minutes", 30)),
                ),
            )
            existing_pbs.add(pname)
            playbooks_created += 1

    return {
        "pack_total": len(STANDARD_PACK),
        "jobs_created": jobs_created,
        "jobs_existing": jobs_existing,
        "playbooks_created": playbooks_created,
        "playbooks_existing": playbooks_existing,
        "skills_synced": skills_synced,
    }


def dry_run_drill_playbook(playbook_id: int, actor: str = "drill") -> dict[str, Any]:
    """对指定处置预案执行一次无副作用的「干跑演练（Dry-Run Drill）」并记录演练历史。"""
    with _pg_conn("zebra_alert") as aconn, aconn.cursor() as acur:
        acur.execute(
            "SELECT id, name, match, job_name, cooldown_minutes, enabled FROM alert_playbooks WHERE id = %s",
            (playbook_id,),
        )
        pb = acur.fetchone()
        if not pb:
            raise HTTPException(404, f"预案 #{playbook_id} 不存在")
        pbid, pb_name, pb_match, job_name, cooldown, pb_enabled = pb

    with _pg_conn("zebra_job") as jconn, jconn.cursor() as jcur:
        jcur.execute("SELECT id, name, kind, steps, target, method, severity FROM jobs WHERE name = %s", (job_name,))
        jrow = jcur.fetchone()

    if not jrow:
        raise HTTPException(404, f"预案绑定的编排任务「{job_name}」在 ZebraJob 中不存在，请先导入标准资产包或创建该任务")

    job_id, _, job_kind, raw_steps, fallback_target, fallback_method, job_sev = jrow
    steps = raw_steps if isinstance(raw_steps, list) else (json.loads(raw_steps) if raw_steps else [])
    if not steps and fallback_target:
        steps = [{"name": "单步调用", "type": "http", "method": fallback_method or "POST", "target": fallback_target}]

    sample_ctx = {
        "alert_id": 0,
        "alert_name": (pb_match or {}).get("name_contains") or "DrillSampleAlert",
        "severity": ((pb_match or {}).get("severity") or ["P1"])[0] if isinstance((pb_match or {}).get("severity"), list) else "P1",
        "service": (pb_match or {}).get("service") or "demo-service",
        "environment": (pb_match or {}).get("environment") or "local",
        "entity_kind": "service",
        "entity_id": "demo-service",
    }

    step_reports: list[dict[str, Any]] = []
    all_ok = True
    t_start = time.perf_counter()

    for idx, st in enumerate(steps, 1):
        stype = str(st.get("type") or "http").lower()
        sname = str(st.get("name") or f"步骤 {idx}")
        sgroup = str(st.get("group") or "")
        t0 = time.perf_counter()

        if stype == "approval":
            step_reports.append({
                "index": idx,
                "name": sname,
                "type": "approval",
                "group": sgroup,
                "mode": "sandbox_simulated",
                "ok": True,
                "ms": 0,
                "detail": f"【审批闸门模拟】将挂起等待人工批准：「{st.get('prompt') or '人工确认'}」（干跑不发催办通知）",
            })
            continue

        method = str(st.get("method") or "GET").upper()
        url = str(_render_vars(st.get("target") or "", sample_ctx))

        if method != "GET":
            # 写方法严禁在干跑中真实触发，仅校验 URL 格式与变量渲染结果
            valid_url = url.startswith(("http://", "https://"))
            if not valid_url:
                all_ok = False
            step_reports.append({
                "index": idx,
                "name": sname,
                "type": "http_write",
                "group": sgroup,
                "mode": "sandbox_intercepted",
                "ok": valid_url,
                "ms": 0,
                "detail": f"【写操作沙盒拦截】已渲染 {method} {url}（干跑不落库、不产生副作用）",
            })
            continue

        # 只读 GET 步骤：执行真实短超时无害连通性核验
        ok = False
        detail = ""
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=2.5) as resp:  # noqa: S310
                code = resp.status
                ok = 200 <= code < 400
                detail = f"只读探活通过：GET {url} → HTTP {code}"
        except urllib.error.HTTPError as exc:
            ok = exc.code in (401, 403)
            detail = f"GET {url} → HTTP {exc.code}"
        except Exception as exc:  # noqa: BLE001
            ok = False
            detail = f"GET {url} 不可达：{type(exc).__name__}"

        if not ok:
            all_ok = False
        step_reports.append({
            "index": idx,
            "name": sname,
            "type": "http_read",
            "group": sgroup,
            "mode": "live_readonly_probe",
            "ok": ok,
            "ms": int((time.perf_counter() - t0) * 1000),
            "detail": detail,
        })

    total_ms = int((time.perf_counter() - t_start) * 1000)
    drill_status = "drilled" if all_ok else "drill_failed"
    drill_note = f"[{actor}] 干跑演练{'通过' if all_ok else '发现不可达步骤'}（共 {len(step_reports)} 步，耗时 {total_ms}ms，零写副作用）"

    # 记录进 alert_playbook_runs 演练历史（alert_id=NULL 代表演练干跑，不计入故障告警）
    try:
        with _pg_conn("zebra_alert") as aconn, aconn.cursor() as acur:
            acur.execute(
                """DO $$
                   BEGIN
                     IF EXISTS (
                       SELECT 1 FROM pg_constraint
                       WHERE conname = 'alert_playbook_runs_status_check'
                         AND pg_get_constraintdef(oid) NOT LIKE '%drilled%'
                     ) THEN
                       ALTER TABLE alert_playbook_runs DROP CONSTRAINT alert_playbook_runs_status_check;
                       ALTER TABLE alert_playbook_runs ADD CONSTRAINT alert_playbook_runs_status_check
                         CHECK (status IN ('triggered', 'skipped_cooldown', 'failed', 'drilled', 'drill_failed'));
                     END IF;
                   END $$;"""
            )
            acur.execute(
                """INSERT INTO alert_playbook_runs (playbook_id, alert_id, job_name, status, error, payload)
                   VALUES (%s, NULL, %s, %s, %s, %s::jsonb)""",
                (
                    int(pbid),
                    str(job_name),
                    drill_status,
                    drill_note,
                    json.dumps({"drill": True, "actor": actor, "steps": step_reports}, ensure_ascii=False),
                ),
            )
    except Exception:  # noqa: BLE001
        pass

    return {
        "playbook_id": int(pbid),
        "playbook_name": str(pb_name),
        "enabled": bool(pb_enabled),
        "cooldown_minutes": int(cooldown),
        "match": pb_match or {},
        "job_id": int(job_id),
        "job_name": str(job_name),
        "job_severity": str(job_sev),
        "ok": all_ok,
        "status": drill_status,
        "duration_ms": total_ms,
        "note": drill_note,
        "steps": step_reports,
    }
