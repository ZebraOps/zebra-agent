"""全渠道模型流式/非流式统一计费、每日/每月预算配额与超额告警熔断。

合流范围（消除流式计费盲区）：
1. 小马助手（zebra_cicd.agent_llm_call）：含多轮工具循环、后台摘要与主备自动降级（fallback_from）记录。
2. 知识库问答（zebra_rag.query_history）：含同步问答与 SSE 流式问答（stream_options.include_usage=true），
   自动排除 X-Zebra-Test 自测流量，并按匹配模型的单价折算费用。
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from typing import Any

import psycopg2

from assistant.model_cli import _conn
from assistant.pricing import compute_cost

_SCHEMA_READY = False
_LAST_BUDGET_ALERT_AT = 0.0


def _rag_conn():
    host = os.environ.get("PG_SERVER") or os.environ.get("PG_HOST") or "127.0.0.1"
    port = os.environ.get("PG_PORT") or ""
    if ":" in host:
        host, _, emb = host.rpartition(":")
        port = port or emb
    port_num = int(port) if port.isdigit() else 15432
    return psycopg2.connect(
        host=host,
        port=port_num,
        dbname=os.environ.get("PG_DB_RAG", "zebra_rag"),
        user=os.environ.get("PG_USER", "zebra"),
        password=os.environ.get("PG_PASSWORD", "local-dev-only-2026"),
        connect_timeout=2,
    )


def ensure_billing_schema() -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE agent_model ADD COLUMN IF NOT EXISTS fallback_model_id BIGINT")
        cur.execute("ALTER TABLE agent_llm_call ADD COLUMN IF NOT EXISTS fallback_from TEXT")
        cur.execute(
            """INSERT INTO platform_config
                 (key, group_key, label, value, default_value, value_type, secret, description, restart_required)
               VALUES
                 ('feature.agent.daily_budget_yuan', '模型与向量', 'AI 每日费用预算（元）', NULL, '50', 'float', false,
                  '统计小马对话与知识库 RAG（含流式问答）当日总费用；超过阈值自动推送告警，0 表示不限', false),
                 ('feature.agent.monthly_budget_yuan', '模型与向量', 'AI 每月费用预算（元）', NULL, '500', 'float', false,
                  '统计小马与知识库当月总费用预算；0 表示不限', false),
                 ('feature.agent.budget_exceed_readonly', '功能开关', '超预算自动熔断为只读并降级', NULL, 'true', 'bool', false,
                  '开启后，一旦当日或当月费用达到预算阈值，小马自动切回只读保护并优先切备选模型', false)
               ON CONFLICT (key) DO NOTHING"""
        )
    _SCHEMA_READY = True


def _read_budget_config(conn) -> dict[str, Any]:
    daily = 50.0
    monthly = 500.0
    exceed_ro = True
    with conn.cursor() as cur:
        cur.execute(
            """SELECT key, COALESCE(value, default_value)
               FROM platform_config
               WHERE key IN (
                 'feature.agent.daily_budget_yuan',
                 'feature.agent.monthly_budget_yuan',
                 'feature.agent.budget_exceed_readonly'
               )"""
        )
        for k, v in cur.fetchall():
            raw = str(v or "").strip()
            try:
                if k == "feature.agent.daily_budget_yuan":
                    daily = max(0.0, float(raw))
                elif k == "feature.agent.monthly_budget_yuan":
                    monthly = max(0.0, float(raw))
                elif k == "feature.agent.budget_exceed_readonly":
                    exceed_ro = raw.lower() in ("1", "true", "yes", "on")
            except ValueError:
                pass
    return {"daily_budget": daily, "monthly_budget": monthly, "exceed_readonly": exceed_ro}


def _rag_usage_stats(price_by_model: dict[str, tuple[float, float]]) -> dict[str, Any]:
    """从 zebra_rag.query_history 汇总同步与流式 RAG 问答的今日/本月/30天 token 与折算费用。"""
    default_price = next(iter(price_by_model.values()), (0.001, 0.002))
    out = {
        "today_cost": 0.0,
        "today_tokens": 0,
        "today_calls": 0,
        "month_cost": 0.0,
        "month_tokens": 0,
        "month_calls": 0,
        "by_model_30d": {},
    }
    try:
        with _rag_conn() as rconn, rconn.cursor() as cur:
            cur.execute(
                """SELECT COALESCE(model_name, 'rag-default'),
                          COALESCE(prompt_tokens, 0),
                          COALESCE(completion_tokens, 0),
                          (ctime >= CURRENT_DATE) AS is_today,
                          (ctime >= date_trunc('month', CURRENT_DATE)) AS is_month
                   FROM query_history
                   WHERE COALESCE(is_test, false) = false
                     AND ctime >= now() - INTERVAL '30 days'
                     AND (COALESCE(prompt_tokens, 0) > 0 OR COALESCE(completion_tokens, 0) > 0)"""
            )
            for mname, ptok, ctok, is_today, is_month in cur.fetchall():
                pin, pout = price_by_model.get(str(mname), default_price)
                c = compute_cost(
                    cache_hit_tokens=0,
                    cache_miss_tokens=int(ptok),
                    completion_tokens=int(ctok),
                    cost_in=pin,
                    cost_cache_in=pin,
                    cost_out=pout,
                    peak_pricing=False,
                )
                toks = int(ptok) + int(ctok)
                if is_today:
                    out["today_cost"] += c
                    out["today_tokens"] += toks
                    out["today_calls"] += 1
                if is_month:
                    out["month_cost"] += c
                    out["month_tokens"] += toks
                    out["month_calls"] += 1
                bm = out["by_model_30d"].setdefault(str(mname), {"calls": 0, "tokens": 0, "cost": 0.0})
                bm["calls"] += 1
                bm["tokens"] += toks
                bm["cost"] += c
    except Exception:  # noqa: BLE001
        pass
    return out


def _push_budget_alert(reason: str, today_cost: float, month_cost: float, cfg: dict[str, Any]) -> None:
    global _LAST_BUDGET_ALERT_AT
    now = time.time()
    if now - _LAST_BUDGET_ALERT_AT < 300:
        return
    _LAST_BUDGET_ALERT_AT = now
    alert_url = os.environ.get("ZEBRA_ALERT_URL", "http://127.0.0.1:4127").rstrip("/")
    payload = {
        "name": "ModelBudgetExceeded",
        "severity": "P1",
        "service": "zebra-xiaoma",
        "environment": "local",
        "signal_kind": "metric",
        "entity_kind": "service",
        "entity_id": "zebra-xiaoma",
        "summary": reason,
        "description": (
            f"今日累计 ¥{today_cost:.4f}（预算 ¥{cfg['daily_budget']}），"
            f"本月累计 ¥{month_cost:.4f}（预算 ¥{cfg['monthly_budget']}）"
        ),
        "status": "firing",
    }
    try:
        req = urllib.request.Request(
            f"{alert_url}/alert/api/ingest/generic",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.5):  # noqa: S310
            pass
    except Exception:  # noqa: BLE001
        pass


def billing_summary(trigger_alert_if_exceeded: bool = True) -> dict[str, Any]:
    """返回全平台（小马 SSE + RAG 同步/流式）统一账单、预算水位与近 7 天降级统计。"""
    ensure_billing_schema()
    with _conn() as conn:
        cfg = _read_budget_config(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT model, COALESCE(cost_in, 0), COALESCE(cost_out, 0) FROM agent_model")
            price_map = {str(r[0]): (float(r[1]), float(r[2])) for r in cur.fetchall()}

            cur.execute(
                """SELECT COALESCE(sum(cost), 0),
                          COALESCE(sum(prompt_tokens + completion_tokens), 0),
                          count(*)
                   FROM agent_llm_call
                   WHERE created_at >= CURRENT_DATE"""
            )
            xm_t_cost, xm_t_toks, xm_t_calls = cur.fetchone()

            cur.execute(
                """SELECT COALESCE(sum(cost), 0),
                          COALESCE(sum(prompt_tokens + completion_tokens), 0),
                          count(*)
                   FROM agent_llm_call
                   WHERE created_at >= date_trunc('month', CURRENT_DATE)"""
            )
            xm_m_cost, xm_m_toks, xm_m_calls = cur.fetchone()

            cur.execute(
                """SELECT count(*) FROM agent_llm_call
                   WHERE COALESCE(fallback_from, '') <> ''
                     AND created_at >= now() - INTERVAL '7 days'"""
            )
            failovers_7d = int(cur.fetchone()[0])

            cur.execute(
                """SELECT model,
                          count(*),
                          COALESCE(sum(prompt_tokens + completion_tokens), 0),
                          COALESCE(sum(cost), 0),
                          sum(CASE WHEN status = 'error' THEN 1 ELSE 0 END),
                          sum(CASE WHEN COALESCE(fallback_from, '') <> '' THEN 1 ELSE 0 END)
                   FROM agent_llm_call
                   WHERE created_at >= now() - INTERVAL '30 days'
                   GROUP BY model"""
            )
            by_model: dict[str, dict[str, Any]] = {}
            for m, calls, toks, cost, errs, fbs in cur.fetchall():
                by_model[str(m)] = {
                    "model": str(m),
                    "xiaoma_calls": int(calls),
                    "rag_calls": 0,
                    "tokens": int(toks),
                    "cost": round(float(cost), 4),
                    "errors": int(errs or 0),
                    "failover_hits": int(fbs or 0),
                }

    rag = _rag_usage_stats(price_map)
    for mname, rstat in rag["by_model_30d"].items():
        entry = by_model.setdefault(
            mname,
            {"model": mname, "xiaoma_calls": 0, "rag_calls": 0, "tokens": 0, "cost": 0.0, "errors": 0, "failover_hits": 0},
        )
        entry["rag_calls"] += rstat["calls"]
        entry["tokens"] += rstat["tokens"]
        entry["cost"] = round(float(entry["cost"]) + float(rstat["cost"]), 4)

    today_cost = round(float(xm_t_cost) + float(rag["today_cost"]), 4)
    month_cost = round(float(xm_m_cost) + float(rag["month_cost"]), 4)

    daily_exceeded = cfg["daily_budget"] > 0 and today_cost >= cfg["daily_budget"]
    monthly_exceeded = cfg["monthly_budget"] > 0 and month_cost >= cfg["monthly_budget"]
    exceeded = daily_exceeded or monthly_exceeded
    reason = ""
    if daily_exceeded:
        reason = f"当日 AI 模型费用 ¥{today_cost:.4f} 已达每日预算上限 ¥{cfg['daily_budget']}"
    elif monthly_exceeded:
        reason = f"当月 AI 模型费用 ¥{month_cost:.4f} 已达每月预算上限 ¥{cfg['monthly_budget']}"

    if exceeded and trigger_alert_if_exceeded:
        _push_budget_alert(reason, today_cost, month_cost, cfg)

    return {
        "budget": {
            "daily_budget_yuan": cfg["daily_budget"],
            "monthly_budget_yuan": cfg["monthly_budget"],
            "exceed_readonly": cfg["exceed_readonly"],
            "exceeded": exceeded,
            "reason": reason,
        },
        "today": {
            "cost_yuan": today_cost,
            "tokens": int(xm_t_toks) + int(rag["today_tokens"]),
            "xiaoma_calls": int(xm_t_calls),
            "rag_calls": int(rag["today_calls"]),
        },
        "month": {
            "cost_yuan": month_cost,
            "tokens": int(xm_m_toks) + int(rag["month_tokens"]),
            "xiaoma_calls": int(xm_m_calls),
            "rag_calls": int(rag["month_calls"]),
        },
        "failovers_7d": failovers_7d,
        "by_model_30d": sorted(by_model.values(), key=lambda x: x["cost"], reverse=True),
    }
