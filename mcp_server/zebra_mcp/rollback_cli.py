"""回滚命令：把一条已执行的写操作恢复回执行前的状态。

依据是审批单里存下的 `pre_state`（执行前抓的对象快照）。
适用：update_*（PUT 回原值）。create_* 需要 delete 补偿（destructive，暂不自动）；
delete_* 无法恢复（没快照就没法重建），只能人工介入——这条限制是刻意的。

用法：
    python -m zebra_mcp.rollback_cli 7 --by 陈文明        # 7 = approval_id
    python -m zebra_mcp.rollback_cli 7 --dry-run
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    from .store import Store
    from .server import (GatewayClient, GATEWAY, USER, PASSWORD, AUDIT_LOG,
                         load_catalog, load_hints as server_load_hints)
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from store import Store                                   # type: ignore[no-redef]
    from server import (GatewayClient, GATEWAY, USER, PASSWORD,   # type: ignore[no-redef]
                        AUDIT_LOG, load_catalog, load_hints as server_load_hints)

ROOT = Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="rollback_cli", description="回滚一次已执行的写操作")
    ap.add_argument("approval_id", type=int)
    ap.add_argument("--by", default="human")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    store = Store(AUDIT_LOG, actor=f"rollback:{args.by}")
    if not store.available:
        print("[error] 连不上 PG", file=sys.stderr)
        return 2

    row = store.get_approval(args.approval_id)
    if not row:
        print(f"[error] 审批单 {args.approval_id} 不存在", file=sys.stderr)
        return 2
    if row["status"] != "executed":
        print(f"[error] 只有 executed 的写操作能回滚，当前 {row['status']}", file=sys.stderr)
        return 1
    pre = row.get("pre_state")
    if not pre:
        print("[error] 没有 pre_state 快照，无法回滚（create/delete 类动作不自动回滚）", file=sys.stderr)
        return 1

    call_args = row["args"] or {}
    params = call_args.get("params") or {}
    if not params:
        print("[error] 审批单里没有路径参数，无法定位对象", file=sys.stderr)
        return 1

    # 找到原始动作对应的接口，用同样的路径把 pre_state 写回去
    catalog = load_catalog()
    tool = next((t for t in catalog["tools"] if t["name"] == row["tool"]), None)
    spec = next((a for a in (tool or {}).get("actions", []) if a["id"] == row["action"]), None)
    if spec is None:
        print(f"[error] 目录里找不到 {row['tool']}.{row['action']}", file=sys.stderr)
        return 1
    if spec["method"] not in ("PUT", "PATCH"):
        print(f"[error] 只支持 PUT/PATCH 类动作的回滚，当前 {spec['method']}", file=sys.stderr)
        return 1

    body = {k: v for k, v in pre.items()
            if k not in ("user_id", "ctime", "utime", "etime", "last_ip", "last_login", "disable_at")}
    # 只回填该动作真正接受的字段，且丢掉 None（password=null 会让 RBAC 500）
    hints = server_load_hints()
    allowed = (hints.get(f'{row["tool"]}.{row["action"]}') or {}).get("body_fields")
    if allowed:
        body = {k: v for k, v in body.items() if k in allowed and v is not None}
    else:
        body = {k: v for k, v in body.items() if v is not None}
    if args.dry_run:
        print(json.dumps({"would_call": {"method": spec["method"],
                                         "path": spec.get("gw_path") or spec["path"],
                                         "params": params, "body": body}},
                         ensure_ascii=False, indent=2))
        return 0

    client = GatewayClient(GATEWAY, USER, PASSWORD)
    res = client.call(spec["method"], spec.get("gw_path") or spec["path"],
                      params=params, query={}, body=body)
    ok = 200 <= res["http_status"] < 300

    original_call = store.find_tool_call_by_approval(args.approval_id)
    store.log_call(tool=row["tool"], action=f'rollback:{row["action"]}', perm=row["perm"],
                   risk="write", args={"action": f'rollback:{row["action"]}', "params": params, "body": body}, dry_run=False,
                   http_status=res["http_status"], duration_ms=0, approved_by=args.by,
                   approval_id=args.approval_id, verify_status="verified" if ok else "failed",
                   error=None if ok else "rollback_failed", rollback_of=original_call)

    store.mark_executed(args.approval_id, ok=True,
                        result={"rolled_back": ok, "by": args.by, "http_status": res["http_status"]})
    print(json.dumps({"rollback": "ok" if ok else "failed",
                      "original_tool_call": original_call,
                      "http_status": res["http_status"], "body": res["body"]},
                     ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
