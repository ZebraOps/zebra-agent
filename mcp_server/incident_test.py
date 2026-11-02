"""incident 状态机测试：正向全流程 + 三类拒绝（非法迁移、缺字段、未批准就 acting）。

用法：
    F:/code/.venv-mcp/Scripts/python.exe mcp_server/incident_test.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp_server" / "zebra_mcp"))

from incidents import IncidentError, Incidents   # noqa: E402
from store import Store                          # noqa: E402

PY = sys.executable
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "mcp_server")}


def psql(sql: str) -> str:
    out = subprocess.run(["docker", "exec", "zebra-pg", "psql", "-U", "zebra", "-d", "zebra_cicd", "-Atc", sql],
                         capture_output=True, text=True, encoding="utf-8")
    return (out.stdout or out.stderr).strip()


def expect_error(label: str, fn) -> bool:
    try:
        fn()
    except IncidentError as exc:
        print(f"  ✓ {label} → 被拒：{exc}")
        return True
    print(f"  ✗ {label} → 竟然通过了！")
    return False


def main() -> int:
    store = Store(ROOT / "logs" / "tool_calls.jsonl", actor="陈文明")
    inc = Incidents(store)
    ok = True

    iid = inc.create(title="订单服务 5xx 升高", actor="陈文明", severity="high",
                     symptom="5xx 从 0.2% 升到 7%，持续 8 分钟")
    print(f"① 创建 incident #{iid}（observe）")

    print("② 拒绝项检查：")
    ok &= expect_error("observe → acting（跨状态）",
                       lambda: inc.advance(iid, "acting", actor="陈文明", tool_call_ids=[1]))
    ok &= expect_error("进入 hypothesize 但没给 hypothesis",
                       lambda: inc.advance(iid, "hypothesize", actor="陈文明"))

    row = inc.advance(iid, "hypothesize", actor="陈文明",
                      hypothesis="连接池被打满，DB 侧 wait 队列堆积", note="日志全是 pool timeout")
    print(f"③ hypothesize ok（state={row['state']}）")

    ok &= expect_error("进入 plan 但没给 plan",
                       lambda: inc.advance(iid, "plan", actor="陈文明"))

    plan = {"steps": ["确认 PG 连接数与 wait_event", "扩容连接池到 100", "观察 5xx 5 分钟"],
            "expected": "5xx 回落到 1% 以下", "rollback": "把 max_connections 调回 40 并重启服务"}
    row = inc.advance(iid, "plan", actor="陈文明", plan=plan, note="三步走")
    print(f"④ plan ok（steps={len(plan['steps'])}）")

    # 造一张 pending 审批单（复用真实表结构）
    aid = store.create_approval(tool="gateway_admin", action="reload", perm="gateway:admin:routes:reload",
                                risk="write", args={"action": "reload", "params": {}, "query": {}, "body": None})
    row = inc.advance(iid, "awaiting_approval", actor="陈文明", approval_id=aid, note="等审批")
    print(f"⑤ awaiting_approval ok（approval_id={aid}）")

    ok &= expect_error("审批还是 pending 就进 acting",
                       lambda: inc.advance(iid, "acting", actor="陈文明",
                                           approval_id=aid, tool_call_ids=[1]))

    store.decide(aid, approve=True, by="陈文明")
    tc = int(psql("select id from agent_tool_call order by id desc limit 1;") or 1)
    row = inc.advance(iid, "acting", actor="陈文明", approval_id=aid, tool_call_ids=[tc], note="执行扩容")
    print(f"⑥ acting ok（tool_calls={[tc]}）")

    row = inc.advance(iid, "verifying", actor="陈文明",
                      verify_result={"http_5xx_pct": 0.4, "window_min": 5, "pass": True})
    print(f"⑦ verifying ok")

    row = inc.advance(iid, "closed", actor="陈文明", note="5xx 回落到 0.4%，连接池稳定")
    print(f"⑧ closed ok（closed_at={row['closed_at']}）")

    ok &= expect_error("closed 之后再迁移",
                       lambda: inc.advance(iid, "plan", actor="陈文明"))

    print("\n⑨ 时间线（这就是回放页的数据源）：")
    for e in inc.timeline(iid):
        print(f"  {e['ts']:%H:%M:%S}  {str(e['from_state']):<18} → {e['to_state']:<18} [{e['actor']}] {e['note'] or ''}")

    print("\n⑩ 数据库视图 v_incident_timeline 行数:",
          psql(f"select count(*) from v_incident_timeline where incident_id={iid};"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
