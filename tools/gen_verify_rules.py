#!/usr/bin/env python3
"""为写操作自动生成 Verify 规则（tools/verify_rules.auto.yaml）。

只做**语义成立**的自动规则，不硬凑覆盖率：
  - update_*  → 回查 get_one，期望 200（对象还在且可读）
生成后与手写的 tools/verify_rules.yaml 合并使用（手写优先）。

**故意不自动生成的两类**：
  - create → list：列表分页/过滤会让"没查到"不等于"没创建"，验证会变成假阳性
  - delete  → get_one 404：delete 属于 destructive，当前未对 agent 开放，无需规则

用法：
    python tools/gen_verify_rules.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "tools" / "catalog.yaml"
OUT = ROOT / "tools" / "verify_rules.auto.yaml"


def main() -> int:
    catalog = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    rules = []
    for tool in catalog["tools"]:
        ids = {a["id"]: a for a in tool["actions"]}
        if "get_one" not in ids:
            continue
        for a in tool["actions"]:
            if a["risk"] != "write" or not a["action"].startswith("update"):
                continue
            rules.append({
                "tool": tool["name"],
                "action": a["id"],
                "then": {"tool": tool["name"], "action": "get_one", "params_from": "path"},
                "expect": {"http_status": 200},
                "source": "auto",
            })

    OUT.write_text(yaml.safe_dump({"rules": rules}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(f"[auto-verify] 生成 {len(rules)} 条 update→get_one 规则 → {OUT}")
    if not rules:
        print("[auto-verify] 没有可自动生成的动作（检查 catalog）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
