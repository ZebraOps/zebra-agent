#!/usr/bin/env python3
"""从契约快照生成 agent 工具目录（tools/catalog.yaml）。

原则（对应系列第 2 篇的三条收敛规则）：
1. 工具粒度跟「资源」走，不跟「接口」走 —— 分组键 (服务, 资源)
2. 三类路由不给模型：swagger / docs / health
3. 工具风险取该工具所有动作里的最高级

用法：
    python tools/gen_catalog.py                 # 读 contracts/routes_actual.yaml
    python tools/gen_catalog.py --check         # 只校验不写文件（CI 用），有漂移则退出 1
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from collections import OrderedDict, defaultdict

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROUTES = os.path.join(ROOT, "contracts", "routes_actual.yaml")
CATALOG = os.path.join(ROOT, "tools", "catalog.yaml")

RISK_ORDER = {"read": 0, "write": 1, "destructive": 2}

# 明确不给模型的路径/资源：文档、探活、以及 swagger 登录入口
# 除了 swagger，还有三类「模型用不了」的接口：
#   /terminal —— WebSocket 交互会话，不是请求-响应
#   /download —— tar 二进制流
#   /upload   —— multipart 上传，模型没有文件
#   /__internal —— 网关内部运维口（如清鉴权缓存），只给运维脚本用，绝不能进模型工具面
#   /alert/api/ingest/ —— 外部监控源 Webhook 接收端，禁止模型伪造告警注入总线
#   /alert/api/maintenance/ —— 内部定时清理维护口
#   /approve | /reject | /decide —— 人工审批裁决口（第五条地基约束：审批必须人工，绝不暴露给模型）
# 把它们暴露成工具只会让模型反复选错；内部口与审批口暴露出去则是安全问题。
EXCLUDE_PATH_SUBSTR = (
    "swagger", "/terminal", "/download", "/upload", "/__internal",
    "/alert/api/ingest/", "/alert/api/maintenance/",
)
EXCLUDE_EXACT = {
    "/docs", "/health", "/metrics", "/api/login/swagger-token", "/docs/swagger.json",
    "/alert/api/probes/tick", "/alert/api/escalate/run",
    "/alert/api/incidents/backfill", "/alert/api/incidents/reconcile",
    "/job/api/tick",
}
EXCLUDE_PATH_SUFFIX = ("/approve", "/reject", "/decide")
EXCLUDE_RESOURCES = {"docs", "root", "swagger", "__internal"}


def parse_params(path: str) -> list[str]:
    """同时支持 FastAPI 的 {x} 与 gin 的 :x，统一输出参数名。"""
    names = re.findall(r"\{([^}]+)\}", path) + re.findall(r":([A-Za-z_][A-Za-z0-9_]*)", path)
    seen, out = set(), []
    for n in names:
        if n not in seen and n != "*any":
            seen.add(n)
            out.append(n)
    return out


def normalize_path(path: str) -> str:
    """把 :id 统一成 {} 形式（工具层只需要参数名，不需要区分语法）。"""
    return re.sub(r":([A-Za-z_][A-Za-z0-9_]*)", r"{\1}", path)


def is_excluded(route: dict) -> bool:
    path = route["path"]
    if path in EXCLUDE_EXACT:
        return True
    if any(s in path for s in EXCLUDE_PATH_SUBSTR):
        return True
    if path.rstrip("/").endswith(EXCLUDE_PATH_SUFFIX):
        return True
    res = resource_of(route)
    return res in EXCLUDE_RESOURCES


def resource_of(route: dict) -> str:
    perm = route.get("perm") or ""
    parts = perm.split(":")
    return parts[1] if len(parts) > 1 else "unknown"


def canonical_resources(routes: list[dict]) -> dict[tuple[str, str], str | None]:
    """按服务内做单复数归一：同一个服务里常出现 application / applications 两种写法。

    注意必须按 (svc, resource) 隔离：否则 alert 服务的 routes 会把 rbac 服务的 route 误合并成 rbac_routes。
    另外 login 是认证入口，不是资源，不生成工具。
    """
    by_svc: dict[str, set[str]] = defaultdict(set)
    for r in routes:
        by_svc[r["svc"]].add(resource_of(r))
    mapping: dict[tuple[str, str], str | None] = {}
    for svc, names in by_svc.items():
        for n in names:
            if n == "login":
                mapping[(svc, n)] = None
            else:
                mapping[(svc, n)] = n + "s" if (n + "s") in names else n
    return mapping


# 网关的转发规则（与 ZebraGateway service_routes 一致）：
#   rbac    : /rbac + (path - /api)   rewrite=/api
#   cicd    : /cicd + path            rewrite=""
#   gateway : 原样（它自己就是网关）
#   alert   : 原样（服务内路径已是 /alert/api/*，网关 rewrite=/alert）
#   job     : 原样（服务内路径已是 /job/api/*，网关 rewrite=/job）
GW_RULES = {
    "rbac": ("/rbac", "/api"),
    "cicd": ("/cicd", ""),
    "gateway": ("", ""),
    "alert": ("", ""),
    "job": ("", ""),
}


def gateway_path(svc: str, path: str) -> str:
    prefix, rewrite = GW_RULES.get(svc, ("", ""))
    if rewrite and path.startswith(rewrite):
        rest = path[len(rewrite):]
        return (prefix + rest) or (prefix or "/")
    return prefix + path


def action_of(route: dict) -> str:
    return route.get("action") or route["method"].lower()


def assign_action_ids(actions: list[dict]) -> None:
    """给每个动作一个在工具内唯一的 id。

    同一个 tool 里常有多条同名的动作（如 users 下 3 个 get：
    /users/{id}、/users/{id}/job、/users/{id}/roles），必须用路径尾段区分，
    否则模型只会看到三个 "get" 而无法选择。
    """
    counts = {}
    for a in actions:
        counts[a["action"]] = counts.get(a["action"], 0) + 1

    used = set()
    for a in actions:
        if counts[a["action"]] == 1:
            aid = a["action"]
        else:
            tail = a["path"].rstrip("/").split("/")[-1]
            if tail.startswith("{"):
                suffix = "one"          # /users/{user_id} → get_one / update_one / delete_one
            else:
                segs = [s for s in a["path"].split("/") if s and not s.startswith("{")]
                suffix = segs[-1] if segs else "item"
            aid = f'{a["action"]}_{suffix}'
        base, i = aid, 2
        while aid in used:           # 极端情况下再撞，加序号
            aid = f"{base}_{i}"
            i += 1
        used.add(aid)
        a["id"] = aid



# k8s 的资源都挂在 cicd:k8s 这一个权限前缀下，按 (服务, 资源) 分组会把
# 集群增删、工作负载、Pod、配置、伸缩全塞进一个 35 动作的工具里 —— 模型无法可靠选择。
# 这里按路径再切一刀：/api/k8s/clusters/{id}/<sub> 归到 k8s_<sub>。
K8S_SUB = {
    "workloads": "k8s_workloads",
    "pods": "k8s_pods",
    "configmaps": "k8s_configmaps",
    "secrets": "k8s_secrets",
    "pvcs": "k8s_pvcs",
    "cronjobs": "k8s_cronjobs",
    "jobs": "k8s_jobs",
    "hpas": "k8s_hpas",
    "nodes": "k8s_nodes",
    "events": "k8s_events",
    "namespaces": "k8s_namespaces",
    "overview": "k8s_overview",
    "diagnose-context": "k8s_diagnostics",
}


def group_key(route: dict, canon: dict) -> tuple[str, str] | None:
    res = canon.get((route["svc"], resource_of(route)))
    if res is None:
        return None
    if res == "k8s":
        path = route["path"]
        m = re.search(r"/k8s/clusters/(?:\{[^}]+\}|:[A-Za-z_][A-Za-z0-9_]*)/([a-z0-9-]+)", path)
        if m and m.group(1) in K8S_SUB:
            return route["svc"], K8S_SUB[m.group(1)]
        if re.search(r"/k8s/clusters/(?:\{[^}]+\}|:[A-Za-z_][A-Za-z0-9_]*)", path):
            return route["svc"], "k8s_cluster"
        return route["svc"], "k8s_clusters"
    return route["svc"], res


def rename_k8s_params(path: str) -> str:
    """把 /k8s/clusters/{id} 的 id 改名成 cluster_id。

    路径参数在 gin 里是位置参数，改名不影响调用（/clusters/1/configmaps 照样命中），
    但对模型意义很大：{id} 没有语义，实测模型会在 id / cluster_id 之间反复试错，
    一个两键 ConfigMap 查了 6 步。改名后 schema 自带含义。
    """
    return re.sub(r"(/k8s/clusters/)(?:\{[^}]+\}|:[A-Za-z_][A-Za-z0-9_]*)(?=/|$)",
                  r"\g<1>{cluster_id}", path)

def build_catalog(routes: list[dict]) -> dict:
    groups: "OrderedDict[tuple[str, str], list[dict]]" = defaultdict(list)
    canon = canonical_resources(routes)
    excluded = []
    for r in routes:
        if is_excluded(r):
            excluded.append(r)
            continue
        key = group_key(r, canon)
        if key is None:          # login 这类非资源入口
            excluded.append(r)
            continue
        groups[key].append(r)

    tools = []
    for (svc, res), rs in sorted(groups.items()):
        actions = []
        for r in sorted(rs, key=lambda x: (RISK_ORDER.get(x["risk"], 9), x["path"])):
            actions.append(
                {
                    "action": action_of(r),
                    "method": r["method"],
                    "path": rename_k8s_params(normalize_path(r["path"])),
                    "gw_path": gateway_path(r["svc"], rename_k8s_params(normalize_path(r["path"]))),
                    "perm": r["perm"],
                    "risk": r["risk"],
                    "params": parse_params(rename_k8s_params(normalize_path(r["path"]))),
                }
            )
        risk_max = max((a["risk"] for a in actions), key=lambda x: RISK_ORDER.get(x, 9))
        assign_action_ids(actions)
        verbs = sorted({a["id"] for a in actions})
        tools.append(
            {
                "name": f"{svc}_{res}",
                "service": svc,
                "resource": res,
                "risk_max": risk_max,
                "description": f"{svc} 的 {res}：支持 {', '.join(verbs)}",
                "actions": actions,
            }
        )

    stats = {
        "routes_total": len(routes),
        "routes_excluded": len(excluded),
        "routes_exposed": sum(len(t["actions"]) for t in tools),
        "tools": len(tools),
        "actions": sum(len(t["actions"]) for t in tools),
        "read": sum(1 for t in tools for a in t["actions"] if a["risk"] == "read"),
        "write": sum(1 for t in tools for a in t["actions"] if a["risk"] == "write"),
        "destructive": sum(1 for t in tools for a in t["actions"] if a["risk"] == "destructive"),
    }
    excluded_names = sorted({f"{r['method']} {r['path']}" for r in excluded})
    return {
        "version": 1,
        "generated_from": "contracts/routes_actual.yaml",
        "rules": {
            "grouping": "按 (服务, 资源) 聚合，动作用参数表达",
            "excluded": excluded_names,
            "risk_max": "取该工具所有动作中的最高风险",
        },
        "stats": stats,
        "tools": tools,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只校验生成的目录与磁盘上的是否一致")
    args = ap.parse_args()

    routes = yaml.safe_load(open(ROUTES, encoding="utf-8"))["routes"]
    catalog = build_catalog(routes)
    text = yaml.safe_dump(catalog, allow_unicode=True, sort_keys=False, width=120)

    s = catalog["stats"]
    print(
        f"[catalog] 路由 {s['routes_total']} → 排除 {s['routes_excluded']} → "
        f"暴露 {s['routes_exposed']} 条动作 / {s['tools']} 个工具"
    )
    print(f"[catalog] 风险分布 read={s['read']} write={s['write']} destructive={s['destructive']}")

    if args.check:
        current = open(CATALOG, encoding="utf-8").read() if os.path.exists(CATALOG) else ""
        if current.strip() != text.strip():
            print("[catalog] ✗ 目录已漂移，请重跑 python tools/gen_catalog.py", file=sys.stderr)
            return 1
        print("[catalog] ✓ 目录与契约一致")
        return 0

    os.makedirs(os.path.dirname(CATALOG), exist_ok=True)
    with open(CATALOG, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"[catalog] 已写入 {CATALOG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
