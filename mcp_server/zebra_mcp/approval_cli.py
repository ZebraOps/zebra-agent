"""审批命令行：列出待审批、批准、驳回。

用法：
    python -m zebra_mcp.approval_cli list
    python -m zebra_mcp.approval_cli show 3
    python -m zebra_mcp.approval_cli approve 3 --by 陈文明
    python -m zebra_mcp.approval_cli reject 3 --by 陈文明
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    from .store import Store
except ImportError:                                    # 直接跑脚本时
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from store import Store                           # type: ignore[no-redef]

ROOT = Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="approval_cli", description="ZebraOps 写操作审批")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="列出待审批")
    p_show = sub.add_parser("show", help="查看单条")
    p_show.add_argument("id", type=int)
    for name, help_text in (("approve", "批准"), ("reject", "驳回")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("id", type=int)
        p.add_argument("--by", default="human", help="审批人")
    args = ap.parse_args(argv)

    store = Store(ROOT / "logs" / "tool_calls.jsonl")
    if not store.available:
        print("[error] 连不上 PG（检查 deploy/local/stack.env 里的 PG_*）", file=sys.stderr)
        return 2

    if args.cmd == "list":
        rows = store.list_pending()
        if not rows:
            print("没有待审批的写操作。")
            return 0
        print(f"{'ID':>4}  {'时间':<20} {'工具':<18} {'动作':<16} 风险    参数")
        for r in rows:
            print(f"{r['id']:>4}  {r['created_at']:%Y-%m-%d %H:%M:%S} "
                  f"{r['tool']:<18} {r['action']:<16} {r['risk']:<8} "
                  f"{json.dumps(r['args'], ensure_ascii=False)[:80]}")
        return 0

    if args.cmd == "show":
        row = store.get_approval(args.id)
        print(json.dumps(row, ensure_ascii=False, indent=2, default=str) if row else "不存在")
        return 0

    ok = store.decide(args.id, approve=(args.cmd == "approve"), by=args.by)
    if ok:
        print(f"[ok] 审批单 {args.id} 已{'批准' if args.cmd == 'approve' else '驳回'}（{args.by}）")
        return 0
    print(f"[warn] 审批单 {args.id} 不是 pending 状态，未做修改", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
