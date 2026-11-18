#!/usr/bin/env python3
"""对账 CLI：把「执行到一半没补结果」的写操作逐条核对掉。

用法（在 ZebraAgent 根目录）：
    python -m zebra_mcp.reconcile_cli --minutes 2 --dry-run   # 只看结论
    python -m zebra_mcp.reconcile_cli --minutes 2             # 写回结论

退出码：0 = 全部核对完成 / 1 = 仍有 unknown（需要人看）/ 2 = 参数或连接问题
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "mcp_server"))

from zebra_mcp.gateway_client import GatewayClient  # noqa: E402
from zebra_mcp.registry import load_catalog, load_verify_rules, run_verify  # noqa: E402
from zebra_mcp.reconcile import reconcile_once  # noqa: E402
from zebra_mcp.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:4121")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default=os.environ.get("ZEBRA_PASS", ""))
    ap.add_argument("--minutes", type=int, default=2,
                    help="只处理创建超过 N 分钟的 inflight（默认 2，避免抢正在执行的写）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not args.password:
        print("需要 --password 或 ZEBRA_PASS")
        return 2

    # 对账不产生新的业务动作，但仍要一个 trace：Store 的构造会自己补 trace 行
    store = Store(Path(os.path.join(ROOT, "logs", "audit", "reconcile.jsonl")),
                  actor="reconcile", trace_id=None)
    if not store.available:
        print("❌ PG 不可用，无法对账")
        return 2

    client = GatewayClient(base=args.base, user=args.user, password=args.password)
    client.login()
    reg = load_catalog()
    registry = {t["name"]: {a["id"]: a for a in t["actions"]} for t in reg["tools"]}
    rules = load_verify_rules()

    def _verify(rule, registry_, params, body, query):
        return run_verify(rule, registry_, client, params,
                          request_body=body, request_query=query)

    decisions = reconcile_once(store=store, registry=registry, rules=rules,
                               verify_fn=_verify, older_than_minutes=args.minutes,
                               dry_run=args.dry_run)

    if not decisions:
        print(f"✅ 没有超过 {args.minutes} 分钟仍未结账的写操作")
        return 0

    for d in decisions:
        icon = "✅" if d["exec_state"] == "done" else "⚠️"
        print(f"{icon} #{d['id']} {d['tool']}.{d['action']} → {d['exec_state']}")
        print(f"   {d['note']}")

    unknown = [d for d in decisions if d["exec_state"] != "done"]
    if args.dry_run:
        print(f"\n（--dry-run，未写回；其中 {len(unknown)} 条需要人工核对）")
        return 1 if unknown else 0
    if unknown:
        print(f"\n⚠️ {len(unknown)} 条已标记 unknown，请到「审计回放」或直接核对接口确认")
        return 1
    print(f"\n✅ {len(decisions)} 条 inflight 已全部核对为 done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
