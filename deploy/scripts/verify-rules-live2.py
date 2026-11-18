#!/usr/bin/env python3
"""活环境验证（第二批）：把这一轮新升级的强断言真跑一遍。

为什么单独一份而不是改老的：老脚本验证的是「role 改名 / 项目分配 / HPA」，
这一批验证的是「更新类字段回查」「列表定位断言」「ConfigMap 内容比对」。
分开跑的好处是：某一类失败时，输出的失败名单直接指向改了什么。

**统一的写安全原则（这条踩过事故）**：
更新一律「先 GET 读全量，再把全量原样写回」，只让想验证的那个字段可能与库里不同。
绝不能只传要改的字段——PUT 是全量语义，漏传的字段会被清空
（曾经把网关路由的 rewrite 清掉，导致 /rbac 全站 404）。

用法：
    python deploy/scripts/verify-rules-live2.py --password ***
"""
from __future__ import annotations

import argparse
import os
import subprocess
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


def kubectl(*args: str) -> str:
    r = subprocess.run(["docker", "exec", "zebra-control-plane", "kubectl", *args],
                       capture_output=True, text=True, timeout=60)
    return (r.stdout or "") + (r.stderr or "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:4121")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default=os.environ.get("ZEBRA_PASS", ""))
    args = ap.parse_args()
    if not args.password:
        print("需要 --password 或 ZEBRA_PASS")
        return 2

    from zebra_mcp.gateway_client import GatewayClient
    from zebra_mcp.registry import load_catalog, run_verify

    client = GatewayClient(base=args.base, user=args.user, password=args.password)
    client.login()
    reg = load_catalog()
    registry = {t["name"]: {a["id"]: a for a in t["actions"]} for t in reg["tools"]}
    rules = load_rules()

    results = []

    def run(tool: str, action: str, params: dict, body: dict) -> None:
        spec = registry[tool][action]
        write = client.call(spec["method"], spec.get("gw_path") or spec["path"],
                            params=params, query={}, body=body)
        check = run_verify(rules[(tool, action)], registry, client, params,
                           request_body=body, result_body=write["body"])
        results.append((f"{tool}.{action}", write["http_status"], check))

    # ── 1) 构建模板：读全量后原样写回，断 name 字段
    try:
        lst = client.call("GET", "/cicd/api/templates/build", params={}, query={}, body=None)
        items = (lst.get("body") or {}).get("data") or []
        items = items.get("records") if isinstance(items, dict) else items
        tpl = items[0] if items else None
        if not tpl:
            results.append(("cicd_templates.update_one", "跳过",
                            {"status": "skipped", "detail": "库里没有构建模板"}))
        else:
            body = {"name": tpl.get("name"), "language": tpl.get("language"),
                    "dockerfile": tpl.get("dockerfile"), "pipeline": tpl.get("pipeline")}
            run("cicd_templates", "update_one", {"id": tpl["id"]}, body)
    except Exception as e:  # noqa: BLE001
        results.append(("cicd_templates.update_one", "异常", {"status": "failed", "detail": str(e)[:120]}))

    # ── 2) 部署模板
    try:
        lst = client.call("GET", "/cicd/api/templates/deployment", params={}, query={}, body=None)
        items = (lst.get("body") or {}).get("data") or []
        items = items.get("records") if isinstance(items, dict) else items
        tpl = items[0] if items else None
        if not tpl:
            results.append(("cicd_templates.update_one_2", "跳过",
                            {"status": "skipped", "detail": "库里没有部署模板"}))
        else:
            body = {k: tpl.get(k) for k in ("name", "display_name", "description", "template_type",
                                            "content", "variables", "parameters", "version", "status")}
            run("cicd_templates", "update_one_2", {"id": tpl["id"]}, body)
    except Exception as e:  # noqa: BLE001
        results.append(("cicd_templates.update_one_2", "异常", {"status": "failed", "detail": str(e)[:120]}))

    # ── 3) 云厂商
    try:
        lst = client.call("GET", "/cicd/api/vendors", params={}, query={}, body=None)
        items = (lst.get("body") or {}).get("data") or []
        items = items.get("records") if isinstance(items, dict) else items
        v = items[0] if items else None
        if not v:
            results.append(("cicd_vendors.update", "跳过",
                            {"status": "skipped", "detail": "库里没有云厂商"}))
        else:
            body = {k: v.get(k) for k in ("name", "code", "description", "contact", "status") if k in v}
            run("cicd_vendors", "update", {"id": v["id"]}, body)
    except Exception as e:  # noqa: BLE001
        results.append(("cicd_vendors.update", "异常", {"status": "failed", "detail": str(e)[:120]}))

    # ── 4) 组织改名回查（org_name）
    try:
        lst = client.call("GET", "/rbac/organizations", params={}, query={}, body=None)
        items = (lst.get("body") or {}).get("data") or []
        items = items.get("records") if isinstance(items, dict) else items
        org = items[0] if items else None
        if not org:
            results.append(("rbac_organizations.update", "跳过",
                            {"status": "skipped", "detail": "库里没有组织"}))
        else:
            body = {k: org.get(k) for k in ("org_name", "org_code", "parent_id", "level",
                                            "order_num", "org_type")}
            run("rbac_organizations", "update", {"org_id": org["org_id"]}, body)
    except Exception as e:  # noqa: BLE001
        results.append(("rbac_organizations.update", "异常", {"status": "failed", "detail": str(e)[:120]}))

    # ── 5) 网关路由：**必须带 rewrite**（全量写回），断列表里按 prefix 定位的 target
    try:
        lst = client.call("GET", "/admin/routes", params={}, query={}, body=None)
        routes = (lst.get("body") or {}).get("data") or []
        r = next((x for x in routes if x.get("prefix") == "/rbac"), None)
        if not r:
            results.append(("gateway_admin.update", "跳过",
                            {"status": "skipped", "detail": "没有 /rbac 路由"}))
        else:
            body = {"prefix": r.get("prefix"), "target": r.get("target"),
                    "rewrite": r.get("rewrite", ""), "description": r.get("description", ""),
                    "enabled": r.get("enabled", True)}
            run("gateway_admin", "update", {"id": r.get("id") or r.get("ID")}, body)
    except Exception as e:  # noqa: BLE001
        results.append(("gateway_admin.update", "异常", {"status": "failed", "detail": str(e)[:120]}))

    # ── 6) ConfigMap 内容级断言：造一个临时 CM，改内容，回查 data 是否一致，最后删掉
    try:
        ns, name = "default", "zb-verify-cm"
        kubectl("delete", "configmap", name, "-n", ns, "--ignore-not-found")
        kubectl("create", "configmap", name, "--from-literal=k1=v1", "-n", ns)
        body = {"data": {"k1": "v2", "k2": "v3"}}
        spec = registry["cicd_k8s_configmaps"]["update"]
        params = {"cluster_id": 1, "name": name}
        query = {"namespace": ns}
        write = client.call(spec["method"], spec.get("gw_path") or spec["path"],
                            params=params, query=query, body=body)
        check = run_verify(rules[("cicd_k8s_configmaps", "update")], registry, client, params,
                           request_body=body, request_query=query, result_body=write["body"])
        results.append(("cicd_k8s_configmaps.update", write["http_status"], check))
        kubectl("delete", "configmap", name, "-n", ns, "--ignore-not-found")
    except Exception as e:  # noqa: BLE001
        results.append(("cicd_k8s_configmaps.update", "异常", {"status": "failed", "detail": str(e)[:120]}))
        kubectl("delete", "configmap", "zb-verify-cm", "-n", "default", "--ignore-not-found")

    bad = 0
    print()
    for name, http, check in results:
        st = check.get("status")
        icon = "✅" if st == "verified" else ("⏭" if st == "skipped" else "❌")
        if st == "failed" or st == "unverified":
            bad += 1
        print(f"{icon} {name:32s} 写={http} 验证={st}  {check.get('detail', '')}")
    print()
    if bad:
        print(f"❌ {bad} 条新规则在活环境未通过")
        return 1
    print("✅ 第二批活环境验证通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
