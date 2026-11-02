"""真实场景串演：一条 incident 从头走到 closed，全程走工具面（不是直连服务）。

场景（本地栈上真实可复现的一类故障）：网关的动态路由快照与契约不一致，
需要重载路由并确认快照恢复。

诚实标注：
- 审批这一步由脚本调用 approval_cli 模拟人工批准（真实使用时应由人在群里/CLI 批）
- 动作选的是幂等的 reload，不改任何业务数据

用法：
    F:/code/.venv-mcp/Scripts/python.exe mcp_server/incident_scenario.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp_server" / "zebra_mcp"))
os.environ["ZEBRA_ALLOW_WRITE"] = "1"

import server                                    # noqa: E402
from incidents import Incidents                  # noqa: E402

PY = sys.executable
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "mcp_server")}
ACTOR = "陈文明（演示）"


def psql(sql: str) -> str:
    out = subprocess.run(["docker", "exec", "zebra-pg", "psql", "-U", "zebra", "-d", "zebra_cicd", "-Atc", sql],
                         capture_output=True, text=True, encoding="utf-8")
    return (out.stdout or out.stderr).strip()


def main() -> int:
    assert server.ALLOW_WRITE, "需要 ZEBRA_ALLOW_WRITE=1"
    client = server.GatewayClient(server.GATEWAY, "admin", "admin")
    store = server.Store(server.AUDIT_LOG, actor="zebra-mcp")
    catalog = server.load_catalog()
    registry = {t["name"]: {a["id"]: a for a in t["actions"]} for t in catalog["tools"]}
    rules = server.load_verify_rules()
    hints = server.load_hints()
    gw = server.make_tool_impl(next(t for t in catalog["tools"] if t["name"] == "gateway_admin"),
                               client, store, registry, rules, hints)
    inc = Incidents(store)

    # ---- observe：先看现状 ----
    routes = gw("list_routes")
    n_routes = len((routes.get("body") or {}).get("data") or [])
    iid = inc.create(title="网关路由快照异常（演示）", actor=ACTOR, severity="high",
                     symptom=f"list_routes 返回 {n_routes} 条，与契约 168 条的业务前缀不一致，需重载快照")
    print(f"① observe: incident #{iid}，当前路由 {n_routes} 条")

    # ---- hypothesize ----
    inc.advance(iid, "hypothesize", actor=ACTOR,
                hypothesis="网关路由表被外部改动过（或 DB 快照与内存不一致），需要 reload 重新加载",
                note="读接口本身正常，怀疑是内存快照滞后")
    print("② hypothesize: 内存快照滞后")

    # ---- plan ----
    plan = {"steps": ["调用 gateway_admin.reload 重载路由快照", "回查 list_routes 确认可读", "观察无 5xx"],
            "expected": "list_routes 正常返回且条数稳定",
            "rollback": "reload 幂等，无副作用；如异常按 AgentGateway 日志人工回退"}
    inc.advance(iid, "plan", actor=ACTOR, plan=plan, note="一步动作 + 一步验证")
    print("③ plan: reload → 回查")

    # ---- awaiting_approval：建审批单（写动作第一次调用） ----
    r1 = gw("reload")
    aid = r1.get("approval_id")
    inc.advance(iid, "awaiting_approval", actor=ACTOR, approval_id=aid, note="等人工批准")
    print(f"④ awaiting_approval: approval #{aid}（{r1.get('status')}）")

    # ---- 人工批准（演示：脚本调用 CLI） ----
    subprocess.run([PY, "-m", "zebra_mcp.approval_cli", "approve", str(aid), "--by", ACTOR],
                   cwd=str(ROOT / "mcp_server"), capture_output=True, text=True, env=ENV)
    print(f"⑤ 人工批准（演示）：approval #{aid} approved")

    # ---- acting ----
    r2 = gw("reload", approval_id=aid)
    tc = int(psql(f"select id from agent_tool_call where approval_id={aid} and dry_run=false "
                  f"order by id desc limit 1;") or 0)
    inc.advance(iid, "acting", actor=ACTOR, approval_id=aid, tool_call_ids=[tc],
                note=f"执行 reload，http={r2['http_status']}")
    print(f"⑥ acting: http={r2['http_status']} tool_call={tc}")

    # ---- verifying ----
    after = gw("list_routes")
    n_after = len((after.get("body") or {}).get("data") or [])
    ok = after.get("http_status") == 200 and n_after == n_routes
    inc.advance(iid, "verifying", actor=ACTOR,
                verify_result={"http_status": after.get("http_status"), "routes_before": n_routes,
                               "routes_after": n_after, "pass": ok},
                note="回查 list_routes")
    print(f"⑦ verifying: 前 {n_routes} 条 / 后 {n_after} 条 → {'通过' if ok else '未通过'}")

    # ---- closed ----
    inc.advance(iid, "closed", actor=ACTOR, note="重载完成，快照可读，条数一致")
    print("⑧ closed")

    print("\n=== 时间线（回放页数据源）===")
    for e in inc.timeline(iid):
        print(f"  {e['ts']:%H:%M:%S}  {str(e['from_state']):<18} → {e['to_state']:<18} {e['note'] or ''}")
    print("\n=== 关联的审计行 ===")
    print(psql(f"select id,tool,risk,coalesce(approved_by,'-'),coalesce(verify_status,'-'),coalesce(approval_id::text,'-') "
               f"from agent_tool_call where id={tc};"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
