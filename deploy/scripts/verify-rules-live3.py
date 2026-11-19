#!/usr/bin/env python3
"""把「随时可跑」的规则批量在真实环境跑一遍（读全量 → 原样写回 → 回查）。

安全前提（三条，缺一不可）：
  1. **只跑 update 类**：删除/创建类会造脏数据，一律不进这个脚本；
  2. **读全量再原样写回**：只改「写回时值没变」的字段，等价于幂等；绝不能只传要验证的字段
     （PUT 是全量语义，漏传的字段会被清空——这类事故在这个平台上真实发生过）；
  3. **敏感字段一律不回写**：password / token / private_key / secret 等在详情里是掩码或空，
     原样写回会把真值覆盖成空。这类字段直接剔除，让后端保留旧值。

退出码：0 = 全部 verified / 1 = 有 failed / 2 = 环境问题
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "mcp_server"))

import yaml  # noqa: E402

SENSITIVE = re.compile(r"password|token|secret|private_key|client_key|kubeconfig|credential", re.I)
# 服务端管理的字段，回写没意义还可能被拒绝
SERVER_FIELDS = {"id", "created_at", "updated_at", "ctime", "utime", "creator", "updater",
                 "create_time", "update_time"}
ID_NAMES = ("id", "role_id", "user_id", "org_id", "job_id", "menu_id", "func_id",
            "component_id", "position_id", "group_id", "language_id", "vendor_id", "repo_id")


def load_rules() -> dict:
    merged: dict = {}
    for name in ("verify_rules.auto.yaml", "verify_rules.generated.yaml", "verify_rules.yaml"):
        path = os.path.join(ROOT, "tools", name)
        if not os.path.exists(path):
            continue
        data = yaml.safe_load(open(path, encoding="utf-8")) or {}
        for r in data.get("rules") or []:
            merged[(r["tool"], r["action"])] = r
    return merged


def pick_id(rec: dict):
    for k in ID_NAMES:
        if rec.get(k) not in (None, "", 0):
            return k, rec[k]
    return None, None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:4121")
    ap.add_argument("--password", default=os.environ.get("ZEBRA_PASS", ""))
    ap.add_argument("--only", default="", help="只跑匹配这个前缀的规则（工具名）")
    args = ap.parse_args()
    if not args.password:
        print("需要 --password 或 ZEBRA_PASS")
        return 2

    from zebra_mcp.gateway_client import GatewayClient
    from zebra_mcp.registry import load_catalog, run_verify

    c = GatewayClient(base=args.base, user="admin", password=args.password)
    c.login()
    reg = load_catalog()
    registry = {t["name"]: {a["id"]: a for a in t["actions"]} for t in reg["tools"]}
    rules = load_rules()

    # 只挑 update 类，且该工具同时具备读接口
    targets = []
    for (tool, action), rule in sorted(rules.items()):
        if args.only and not tool.startswith(args.only):
            continue
        if not action.startswith("update"):
            continue
        acts = registry.get(tool) or {}
        if not any(a.startswith("get") or a.startswith("list") for a in acts):
            continue
        targets.append((tool, action, rule))

    ok = fail = skip = 0
    for tool, action, rule in targets:
        acts = registry[tool]
        write_spec = acts[action]
        # 找读接口：优先单条 get，退而求其次用 list 取第一条
        # 选「单条详情」而不是 get_history / get_repos / get_users 这类子资源接口：
        # 按字母序取第一个会拿到 get_history（返回列表），回写体就构造不出来
        cands = [a for a in acts if a.startswith("get")
                 and not re.search(r"history|repos|users|logs|projects|refs|metrics|"
                                   r"containers|pods|events|resources|versions|jobs", a)]
        read_name = min(cands, key=len) if cands else None
        list_name = next((a for a in sorted(acts) if a.startswith("list")), None)
        try:
            if read_name:
                spec = acts[read_name]
                # 先用 list 拿一个 id，再按 id 取详情
                if not list_name:
                    print(f"⏭ {tool}.{action:20s} 没有列表接口，取不到样本 id")
                    skip += 1
                    continue
                r = c.call("GET", acts[list_name].get("gw_path") or acts[list_name]["path"],
                           params={}, query={}, body=None)
                recs = ((r.get("body") or {}).get("data") or {})
                recs = recs.get("records") if isinstance(recs, dict) else recs
                if not recs:
                    print(f"⏭ {tool}.{action:20s} 列表为空，没有样本对象")
                    skip += 1
                    continue
                sample = recs[0]
                idk, idv = pick_id(sample)
                if not idk:
                    print(f"⏭ {tool}.{action:20s} 样本里找不到 id 字段")
                    skip += 1
                    continue
                params = {p: idv for p in (spec.get("params") or [])} or {idk: idv}
                r = c.call("GET", spec.get("gw_path") or spec["path"], params=params, query={}, body=None)
                obj = (r.get("body") or {}).get("data")
                if not isinstance(obj, dict):
                    print(f"⏭ {tool}.{action:20s} 详情不是对象（HTTP {r['http_status']}）")
                    skip += 1
                    continue
            else:
                print(f"⏭ {tool}.{action:20s} 只有列表接口，无法安全构造回写体")
                skip += 1
                continue

            body = {k: v for k, v in obj.items()
                    if k not in SERVER_FIELDS and not SENSITIVE.search(k)}
            wparams = {p: obj.get(p, idv) for p in (write_spec.get("params") or [])}
            if not wparams:
                wparams = {idk: idv}

            w = c.call(write_spec["method"], write_spec.get("gw_path") or write_spec["path"],
                       params=wparams, query={}, body=body)
            if w["http_status"] >= 400:
                print(f"❌ {tool}.{action:20s} 写回失败 HTTP {w['http_status']} {str(w.get('body'))[:80]}")
                fail += 1
                continue

            check = run_verify(rule, registry, c, wparams, request_body=body,
                               result_body=w.get("body"))
            if check.get("status") == "verified":
                print(f"✅ {tool}.{action:20s} verified")
                ok += 1
            else:
                print(f"❌ {tool}.{action:20s} {check.get('status')} {str(check.get('detail'))[:90]}")
                fail += 1
        except Exception as exc:  # noqa: BLE001
            print(f"❌ {tool}.{action:20s} 异常 {type(exc).__name__}: {str(exc)[:80]}")
            fail += 1

    print(f"\n通过 {ok} / 失败 {fail} / 跳过 {skip}（共 {len(targets)} 条 update 规则）")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
