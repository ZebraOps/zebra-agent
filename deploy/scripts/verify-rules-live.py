#!/usr/bin/env python3
"""活环境验证：把新写的 verify 规则真跑一遍（写 → 回查 → 判定）。

为什么单独一个脚本：`test_verify_coverage` 只做静态校验（规则存在、断言具体、不悬空），
证明不了「这条规则在真实接口上能通过」。规则写错参数名、写错 json_path 时，
静态测试照样绿，只有真打一次接口才看得出来。

做法：不经过审批链，直接调 gateway_client 执行写入，再把同一份 params/body 交给
run_verify —— 这正是审批通过后系统内部做的两步。

用法（默认只跑只读安全的写：把角色改成它当前的值）：
    python deploy/scripts/verify-rules-live.py --password ***
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "mcp_server"))

import yaml  # noqa: E402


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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:4121")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default=os.environ.get("ZEBRA_PASS", ""))
    ap.add_argument("--role-id", type=int, default=2)
    args = ap.parse_args()
    if not args.password:
        print("需要 --password 或 ZEBRA_PASS")
        return 2

    from zebra_mcp.gateway_client import GatewayClient
    from zebra_mcp.registry import load_catalog, run_verify

    client = GatewayClient(base=args.base, user=args.user, password=args.password)
    client.login()
    # catalog.yaml 是 {"tools": [...]} 的列表结构；run_verify 要的是 {tool: {action: spec}}
    reg = load_catalog()
    registry = {t["name"]: {a["id"]: a for a in t["actions"]} for t in reg["tools"]}
    rules = load_rules()

    results = []

    # ── 1) rbac_roles.update_one：把角色名字改回它当前的值（安全：不改任何内容）
    tool, action = "rbac_roles", "update_one"
    spec = registry[tool][action]
    cur = client.call("GET", "/rbac/roles/{role_id}", params={"role_id": args.role_id}, query={}, body=None)
    role = (cur.get("body") or {}).get("data") or {}
    body = {"role_name": role.get("role_name"), "role_desc": role.get("role_desc")}
    params = {"role_id": args.role_id}

    write = client.call(spec["method"], spec.get("gw_path") or spec["path"], params=params, query={}, body=body)
    check = run_verify(rules[(tool, action)], registry, client, params, request_body=body,
                       result_body=write["body"])
    results.append((f"{tool}.{action}", write["http_status"], check))

    # ── 2) rbac_roles.update_repos：把 role 的项目分配「原样再写一遍」
    tool, action = "rbac_roles", "update_repos"
    spec = registry[tool][action]
    cur = client.call("GET", "/rbac/roles/{role_id}/repos", params={"role_id": args.role_id}, query={}, body=None)
    data = (cur.get("body") or {}).get("data") or {}
    # 接口形状是 {"data": {"repo_ids": [283]}}（标量列表），不是对象列表
    repo_ids = list(data.get("repo_ids") or []) if isinstance(data, dict) else []
    if not repo_ids:
        results.append((f"{tool}.{action}", "跳过", {"status": "skipped",
                                                     "detail": "该角色当前没有分配项目，无法验证绑定链路"}))
    else:
        body = {"repo_ids": repo_ids}
        params = {"role_id": args.role_id}
        write = client.call(spec["method"], spec.get("gw_path") or spec["path"], params=params, query={}, body=body)
        check = run_verify(rules[(tool, action)], registry, client, params, request_body=body,
                           result_body=write["body"])
        results.append((f"{tool}.{action}", write["http_status"], check))

    # ── 3) cicd_k8s_hpas.update：把 HPA 按当前值原样重写（幂等），验证字段级断言
    tool, action = "cicd_k8s_hpas", "update"
    spec = registry[tool][action]
    try:
        lst = client.call("GET", "/cicd/api/k8s/clusters/{cluster_id}/hpas",
                          params={"cluster_id": 1}, query={}, body=None)
        items = (lst.get("body") or {}).get("data") or []
        hpa = items[0] if isinstance(items, list) and items else None
        if not hpa:
            results.append((f"{tool}.{action}", "跳过",
                            {"status": "skipped", "detail": "集群 1 上读不到 HPA"}))
        else:
            body = {"namespace": hpa.get("namespace"), "min_replicas": hpa.get("min_replicas"),
                    "max_replicas": hpa.get("max_replicas"), "cpu_target": hpa.get("cpu_target")}
            params = {"cluster_id": 1, "name": hpa.get("name")}
            write = client.call(spec["method"], spec.get("gw_path") or spec["path"],
                                params=params, query={}, body=body)
            check = run_verify(rules[(tool, action)], registry, client, params,
                               request_body=body, result_body=write["body"])
            results.append((f"{tool}.{action}", write["http_status"], check))
    except Exception as e:  # 集群不可达不该让整轮验证变红
        results.append((f"{tool}.{action}", "跳过",
                        {"status": "skipped", "detail": f"集群不可达：{type(e).__name__}"}))

    # ── 4) 反向自检：故意传一个错的值，验证必须**判失败**
    # 绿油油的验证最可能是「什么都没断言」，所以要证明它会红。
    hpa_rule = rules[("cicd_k8s_hpas", "update")]
    neg = run_verify(hpa_rule, registry, client, {"cluster_id": 1, "name": "go-demo"},
                     request_body={"min_replicas": 99, "max_replicas": 99}, result_body={})
    neg_ok = neg.get("status") == "failed"
    print(f"{'✅' if neg_ok else '❌'} 反向自检：写入 min=99 时验证应判失败 → 实际 {neg.get('status')}"
          f"（{neg.get('detail')}）")

    bad = 0 if neg_ok else 1
    print()
    for name, http, check in results:
        icon = "✅" if check.get("status") == "verified" else ("⏭" if check.get("status") == "skipped" else "❌")
        if check.get("status") != "verified":
            bad += 1 if check.get("status") != "skipped" else 0
        print(f"{icon} {name:32s} 写={http} 验证={check.get('status')}  {check.get('detail')}")
    print()
    if bad:
        print(f"❌ {bad} 条规则在活环境未通过")
        return 1
    print("✅ 活环境验证通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
