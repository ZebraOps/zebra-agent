#!/usr/bin/env python3
"""验证规则「能不能真跑」的分类报告。

## 为什么需要它

`test_verify_coverage` 回答的是「每条写操作**有没有**规则」。
它回答不了「这条规则**能不能在真环境跑**」——而这两件事差得很远：

- 删除类规则要先造一个对象；创建类规则会往库里/集群里写脏数据；
- 部署类动作是异步任务，回查只能看到「已提交」；
- 有些动作的接口本身就只回一句 message，没有可回查的字段。

所以真正该对齐的口径是四分类，而不是一个 100%：

    live       本轮/上一轮在真实环境跑通过（有记录）
    runnable   可以「读全量 → 原样写回 → 回查」，随时能跑
    fixture    要先造数据才能跑（删除类、部分创建类）
    async      异步任务，回查只能看「已提交」

## 用法

    python deploy/scripts/verify-coverage-report.py
    python deploy/scripts/verify-coverage-report.py --json   # 给机器读
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "mcp_server"))

import yaml  # noqa: E402

# 已确认在真实环境跑通过的规则（工具.动作）。
# 这份清单只允许「真的跑过」的人加——它是事实记录，不是愿望清单。
LIVE_VERIFIED = {
    "cicd_deploys.create_batch",
    "cicd_deploys.create_cancel_2",
    "cicd_deploys.create_reorder",
    "cicd_deploys.create_retry",
    "cicd_deploys.create_rollback",
    
    # 2026-11-19：部署操作流水落地后，用真实发布/取消验证
    "cicd_deploys.create_cancel",
    # 2026-11-19：部署操作流水落地后，用真实发布/取消验证
    "cicd_deploys.create_deploys",
    # verify-rules-live.py / live2.py / live3.py（读全量→原样写回）
    "rbac_roles.update_one",
    "rbac_roles.update_repos",
    "cicd_k8s_hpas.update",
    "gateway_admin.update",
    "rbac_organizations.update",
    "cicd_k8s_configmaps.update",
    "cicd_environments.update",
    "cicd_image_registries.update",
    "cicd_languages.update",
    "cicd_linux_machines.update",
    "cicd_param_templates.update",
    "rbac_components.update",
    "rbac_functions.update",
    "rbac_groups.update",
    "rbac_jobs.update",
    "rbac_menus.update",
    "rbac_positions.update",
    "cicd_templates.update_one",
    "cicd_templates.update_one_2",
    # verify-rules-fixture.py（造临时对象 → 写 → 回查 → 清理）
    "cicd_environments.create",
    "cicd_environments.delete",
    "cicd_image_registries.create",
    "cicd_image_registries.delete",
    "cicd_languages.create",
    "cicd_languages.delete",
    "cicd_param_templates.create",
    "cicd_param_templates.delete",
    "cicd_templates.create_build",
    "cicd_templates.create_deployment",
    "cicd_templates.create_one",
    "cicd_templates.delete_one",
    "cicd_templates.delete_one_2",
    "cicd_templates.delete_one_3",
    "gateway_admin.create_routes",
    "gateway_admin.create_whitelists",
    "gateway_admin.delete_one",
    "gateway_admin.delete_one_2",
    "rbac_components.create",
    "rbac_components.delete",
    "rbac_functions.create",
    "rbac_functions.delete",
    "rbac_groups.create",
    "rbac_groups.delete",
    "rbac_jobs.create_jobs",
    "rbac_jobs.create_one",
    "rbac_jobs.delete_one",
    "rbac_jobs.delete_one_2",
    "rbac_menus.create",
    "rbac_menus.delete",
    "rbac_organizations.create",
    "rbac_organizations.delete",
    "rbac_positions.create",
    "rbac_positions.delete",
    "rbac_roles.create_components",
    "rbac_roles.create_functions",
    "rbac_roles.create_menus",
    "rbac_roles.create_roles",
    "rbac_roles.create_users",
    "rbac_roles.delete_components",
    "rbac_roles.delete_functions",
    "rbac_roles.delete_menus",
    "rbac_roles.delete_one",
    "rbac_roles.delete_users",
    "rbac_users.create_roles",
    "rbac_users.create_users",
    "rbac_users.delete_one",
    "rbac_users.delete_roles",
    "cicd_applications.create_applications",
    "cicd_applications.delete_one_2",
    "cicd_git_servers.create_git-servers",
    "cicd_git_servers.create_import-repos",
    "cicd_git_servers.create_sync-repos",
    "cicd_git_servers.delete",
    "cicd_linux_machines.create_linux-machines",
    "cicd_linux_machines.create_one",
    "cicd_linux_machines.delete",
    "cicd_repos.create",
    "cicd_repos.delete",
    "cicd_vendors.create",
    "cicd_vendors.delete",
    "rbac_user_organizations.create",
}

FETCH_PREFIX = ("list", "get")


def classify(tool: str, action: str, catalog: dict) -> str:
    key = f"{tool}.{action}"
    if key in LIVE_VERIFIED:
        return "live"
    if tool == "cicd_deploys":
        return "async"
    if action.startswith("delete"):
        return "fixture"
    if action.startswith("create") or ".create_" in key:
        # 创建类要看有没有单条读接口能按返回 id 回查
        actions = catalog.get(tool) or {}
        if any(a.startswith("get") for a in actions):
            return "fixture"      # 能回查，但要先造对象
        return "async"
    if action.startswith("update"):
        actions = catalog.get(tool) or {}
        if any(a.startswith("get") or a.startswith("list") for a in actions):
            return "runnable"
        return "async"
    if action in ("sync", "test", "connect", "exec") or action.startswith("test"):
        return "async"            # 只有写响应，没有可回查状态
    return "async"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    rules = {}
    for name in ("verify_rules.auto.yaml", "verify_rules.generated.yaml", "verify_rules.yaml"):
        path = os.path.join(ROOT, "tools", name)
        if not os.path.exists(path):
            continue
        data = yaml.safe_load(open(path, encoding="utf-8")) or {}
        for r in data.get("rules") or []:
            rules[(r["tool"], r["action"])] = r

    cat = yaml.safe_load(open(os.path.join(ROOT, "tools", "catalog.yaml"), encoding="utf-8"))
    catalog = {t["name"]: {a["id"] for a in t["actions"]} for t in cat["tools"]}

    buckets: dict[str, list[str]] = {"live": [], "runnable": [], "fixture": [], "async": []}
    for (tool, action) in sorted(rules):
        buckets[classify(tool, action, catalog)].append(f"{tool}.{action}")

    if args.json:
        print(json.dumps({k: v for k, v in buckets.items()}, ensure_ascii=False, indent=1))
        return 0

    total = len(rules)
    print(f"规则总数 {total}\n")
    labels = {
        "live": "真实环境跑通过",
        "runnable": "随时可跑（读全量→原样写回→回查）",
        "fixture": "需先造数据（删除类/创建类）",
        "async": "异步或只有写响应（回查看不到效果）",
    }
    for k in ("live", "runnable", "fixture", "async"):
        print(f"  {labels[k]:32s} {len(buckets[k]):3d} 条")
    print(f"\n可立即扩大覆盖的：{len(buckets['runnable'])} 条")
    for name in buckets["runnable"][:40]:
        print("   ·", name)
    if len(buckets["runnable"]) > 40:
        print(f"   …还有 {len(buckets['runnable']) - 40} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
