"""incident 命令行。

用法：
    python -m zebra_mcp.incident_cli new "订单服务 5xx 升高" --severity high --by 陈文明 --symptom "5xx 从 0.2% 升到 7%"
    python -m zebra_mcp.incident_cli list
    python -m zebra_mcp.incident_cli show 1
    python -m zebra_mcp.incident_cli advance 1 hypothesize --by 陈文明 --note "看日志全是 DB 连接超时" --hypothesis "连接池被打满"
    python -m zebra_mcp.incident_cli advance 1 plan --by 陈文明 --plan-file plan.json
    python -m zebra_mcp.incident_cli advance 1 awaiting_approval --by 陈文明 --approval-id 8
    python -m zebra_mcp.incident_cli advance 1 acting --by 陈文明 --tool-call-ids 14,15
    python -m zebra_mcp.incident_cli advance 1 verifying --by 陈文明 --verify-file verify.json
    python -m zebra_mcp.incident_cli advance 1 closed --by 陈文明 --note "5xx 回落到 0.1%"
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    from .incidents import Incidents, IncidentError
    from .store import Store
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from incidents import Incidents, IncidentError      # type: ignore[no-redef]
    from store import Store                             # type: ignore[no-redef]

ROOT = Path(__file__).resolve().parents[2]


def _load(path: str | None):
    if not path:
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="incident_cli")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_new = sub.add_parser("new")
    p_new.add_argument("title")
    p_new.add_argument("--severity", default="medium")
    p_new.add_argument("--by", dest="actor", required=True)
    p_new.add_argument("--symptom", required=True)

    sub.add_parser("list")
    p_show = sub.add_parser("show")
    p_show.add_argument("id", type=int)

    p_adv = sub.add_parser("advance")
    p_adv.add_argument("id", type=int)
    p_adv.add_argument("to_state")
    p_adv.add_argument("--by", dest="actor", required=True)
    p_adv.add_argument("--note", default="")
    p_adv.add_argument("--symptom")
    p_adv.add_argument("--hypothesis")
    p_adv.add_argument("--plan-file")
    p_adv.add_argument("--approval-id", type=int)
    p_adv.add_argument("--tool-call-ids", help="逗号分隔的 agent_tool_call.id")
    p_adv.add_argument("--verify-file")

    args = ap.parse_args(argv)
    store = Store(ROOT / "logs" / "tool_calls.jsonl", actor=args.actor)
    try:
        inc = Incidents(store)
        if args.cmd == "new":
            iid = inc.create(title=args.title, actor=args.actor, severity=args.severity, symptom=args.symptom)
            print(f"[ok] incident #{iid} 已创建（state=observe）")
            return 0
        if args.cmd == "list":
            rows = inc.list_open()
            if not rows:
                print("没有进行中的 incident。")
                return 0
            print(f"{'ID':>4}  {'时间':<20} {'严重度':<9} {'状态':<18} 标题")
            for r in rows:
                print(f"{r['id']:>4}  {r['created_at']:%Y-%m-%d %H:%M:%S} {r['severity']:<9} {r['state']:<18} {r['title']}")
            return 0
        if args.cmd == "show":
            row = inc.get(args.id)
            if not row:
                print("不存在", file=sys.stderr); return 2
            print(json.dumps(row, ensure_ascii=False, indent=2, default=str))
            print("\n时间线：")
            for e in inc.timeline(args.id):
                print(f"  {e['ts']:%H:%M:%S}  {e['from_state']} → {e['to_state']}  [{e['actor']}] {e['note'] or ''}")
            return 0

        tcids = ([int(x) for x in args.tool_call_ids.split(",")]
                 if args.tool_call_ids else None)
        row = inc.advance(args.id, args.to_state, actor=args.actor, note=args.note,
                          symptom=args.symptom, hypothesis=args.hypothesis,
                          plan=_load(args.plan_file), approval_id=args.approval_id,
                          tool_call_ids=tcids, verify_result=_load(args.verify_file))
        print(f"[ok] incident #{args.id} → {row['state']}")
        return 0
    except IncidentError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
