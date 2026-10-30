# -*- coding: utf-8 -*-
"""契约校验（P0-3 / P0-4）

三件事：
1. 路由漂移：重新抽取的 routes 与提交的 routes_actual.yaml 是否一致
2. 权限点完整：每条路由都有非空 perm，risk ∈ {read,write,destructive}
3. 风险冲突：同一个 perm 不允许既被标 read 又被标 write

退出码非 0 即未通过（CI 用这个）。
"""
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SNAPSHOT = HERE / "routes_actual.yaml"


def load_snapshot(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data.get("routes", [])


def key_of(r):
    return (r["svc"], r["method"], r["path"])


def main():
    repo_root = sys.argv[1] if len(sys.argv) > 1 else "F:/code/zebraops"
    tmp = ROOT / "contracts" / "_routes_fresh.yaml"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "extract_routes.py"),
                    repo_root, str(tmp)], check=True, capture_output=True)

    old = {key_of(r): r for r in load_snapshot(SNAPSHOT)}
    new = {key_of(r): r for r in load_snapshot(tmp)}
    errors, warns = [], []

    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    if added:
        errors.append(f"接口新增未同步契约（{len(added)} 条）：" +
                      "; ".join(f"{m} {p}" for _s, m, p in added[:10]))
    if removed:
        errors.append(f"接口已删除但契约还在（{len(removed)} 条）：" +
                      "; ".join(f"{m} {p}" for _s, m, p in removed[:10]))

    perms = {}
    for k, r in new.items():
        if not r.get("perm"):
            errors.append(f"缺少权限点：{r['method']} {r['path']}")
        if r.get("risk") not in ("read", "write", "destructive"):
            errors.append(f"风险等级非法：{r['method']} {r['path']} -> {r.get('risk')}")
        perms.setdefault(r.get("perm"), set()).add(r.get("risk"))

    for perm, risks in perms.items():
        if len(risks) > 1:
            errors.append(f"同一权限点风险冲突：{perm} -> {sorted(risks)}")

    # 提醒：destructive 数量变化值得人看一眼（不是错误）
    nd = sum(1 for r in new.values() if r["risk"] == "destructive")
    warns.append(f"destructive 路由共 {nd} 条，默认不对模型开放")

    tmp.unlink(missing_ok=True)

    for w in warns:
        print(f"[warn] {w}")
    if errors:
        for e in errors:
            print(f"[fail] {e}")
        print("\n契约未通过。若改动是有意的：make routes 后一并提交 routes_actual.yaml。")
        return 1
    print(f"[ok] 契约通过：{len(new)} 条路由，{len(perms)} 个权限点，0 冲突")
    return 0


if __name__ == "__main__":
    sys.exit(main())
