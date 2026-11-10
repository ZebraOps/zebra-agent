#!/usr/bin/env python3
"""生成 docs/SYSTEM-MAP.md —— 系统地图（唯一事实源是运行时，不是手写文档）。

输入：
  - ZebraCICD 运行时路由   GET /cicd/api/meta/routes（gin 的 Routes()）
  - RBAC 功能点/组件/菜单   GET /rbac/functions|components|menus
  - ZebraAdmin 源码        staticComponents.ts（组件登记）、routes.tsx（前端路由）

输出四张表 + 覆盖缺口：
  1. 菜单树        路径 → 菜单名 → 父级
  2. 接口清单      分组 → 方法 → URI → 权限点是否存在
  3. 组件清单      分组 → 组件名 → 说明 → 代码里是否真的用了
  4. 缺口          有路由没权限点 / 有组件没引用 / 有菜单没前端路由 / 有路由没菜单入口

用法：
  python deploy/scripts/gen-system-map.py                 # 打印到 stdout
  python deploy/scripts/gen-system-map.py --write         # 写入 docs/SYSTEM-MAP.md
  python deploy/scripts/gen-system-map.py --check         # 与磁盘文件比对，不一致退出 1（进 CI）
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:4120")
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "admin")
ADMIN_DIR = os.environ.get("ADMIN_DIR", "F:/code/zebraops/ZebraAdmin")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "docs", "SYSTEM-MAP.md")


def http(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    try:
        with urllib.request.urlopen(urllib.request.Request(BASE + path, data=data, headers=h, method=method), timeout=45) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path} → HTTP {e.code}: {e.read().decode()[:200]}")


def login():
    return http("POST", "/rbac/login/access-token", {"username": ADMIN_USER, "password": ADMIN_PASS})["data"]["token"]


def paged(path, token):
    out, page = [], 1
    while page <= 20:
        sep = "&" if "?" in path else "?"
        d = http("GET", f"{path}{sep}current={page}&size=200", token=token).get("data") or {}
        recs = d.get("records") or d.get("list") or []
        out.extend(recs)
        if len(recs) < 200:
            break
        page += 1
    return out


def read_admin_source():
    comps, routes = [], []
    sc = os.path.join(ADMIN_DIR, "src", "router", "staticComponents.ts")
    rt = os.path.join(ADMIN_DIR, "src", "router", "routes.tsx")
    if os.path.exists(sc):
        for m in re.finditer(r"component_name: '([^']+)', comp_desc: '([^']+)', group_name: '([^']+)'",
                             open(sc, encoding="utf-8").read()):
            comps.append(m.groups())
    if os.path.exists(rt):
        for m in re.finditer(r"\{\s*path:\s*'([^']+)'", open(rt, encoding="utf-8").read()):
            routes.append(m.group(1))
    used = set()
    src = os.path.join(ADMIN_DIR, "src")
    for root, _dirs, files in os.walk(src):
        for f in files:
            if f.endswith((".ts", ".tsx")):
                try:
                    used |= set(re.findall(r"hasComp\(\s*'([^']+)'\s*\)", open(os.path.join(root, f), encoding="utf-8", errors="ignore").read()))
                except Exception:  # noqa: BLE001
                    pass
    return comps, routes, used


def build():
    token = login()
    cicd_routes = http("GET", "/cicd/api/meta/routes", token=token).get("data") or []
    funcs = paged("/rbac/functions", token)
    comps_db = paged("/rbac/components", token)
    menus = paged("/rbac/menus", token)
    comps_src, fe_routes, used = read_admin_source()

    func_keys = {(f.get("method_type"), f.get("uri")) for f in funcs}
    menu_paths = {m.get("path") for m in menus if m.get("path")}

    lines = []
    add = lines.append

    add("# 系统地图（自动生成）")
    add("")
    add("> 由 `deploy/scripts/gen-system-map.py` 从**运行时**生成：gin 路由 + RBAC 权限表 + 前端源码。")
    add("> 不要手改这个文件；改了代码就重跑脚本。`--check` 模式会在 CI 里比对 diff。")
    add("")
    add(f"- 生成时间：{__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M')}")
    add(f"- 后端路由：**{len(cicd_routes)}** 条（ZebraCICD）")
    add(f"- 权限点：**{len(funcs)}** 个（RBAC functions）")
    add(f"- 组件：**{len(comps_db)}** 个（RBAC components，源码登记 {len(comps_src)} 个）")
    add(f"- 菜单：**{len(menus)}** 个（RBAC menus）")
    add(f"- 前端路由：**{len(fe_routes)}** 条（routes.tsx）")
    add("")

    # 1 菜单树
    add("## 1. 菜单树")
    add("")
    add("| 菜单 | 路径 | 父级 |")
    add("|---|---|---|")
    by_id = {m.get("menu_id"): m for m in menus}
    for m in sorted(menus, key=lambda x: (x.get("parent_id") or 0, x.get("order_num") or 0, x.get("menu_id") or 0)):
        parent = by_id.get(m.get("parent_id") or 0, {}).get("menu_name") or "-"
        add(f"| {m.get('menu_name')} | `{m.get('path') or '-'}` | {parent} |")
    add("")

    # 2 接口清单
    add("## 2. 接口清单（按分组）")
    add("")
    add("| 分组 | 方法 | URI | 权限点 |")
    add("|---|---|---|---|")
    for r in sorted(cicd_routes, key=lambda x: (x.get("group_name") or "", x.get("uri") or "")):
        key = (r.get("method_type"), r.get("uri"))
        has = key in func_keys
        add(f"| {r.get('group_name')} | {r.get('method_type')} | `{r.get('uri')}` | {'✅' if has else '❌'} |")
    add("")

    # 3 组件
    add("## 3. 组件清单")
    add("")
    add("| 分组 | 组件 | 说明 | 代码引用 |")
    add("|---|---|---|---|")
    for c in sorted(comps_db, key=lambda x: (x.get("group") or "", x.get("component_name") or "")):
        name = c.get("component_name")
        add(f"| {c.get('group') or '-'} | `{name}` | {c.get('comp_desc') or '-'} | {'✅' if name in used else '—'} |")
    add("")

    # 4 缺口
    add("## 4. 覆盖缺口")
    add("")
    gaps = []
    missing_perm = [(r.get("method_type"), r.get("uri")) for r in cicd_routes if (r.get("method_type"), r.get("uri")) not in func_keys]
    if missing_perm:
        gaps.append(f"- **{len(missing_perm)} 条路由没有对应权限点**（普通用户访问会被拒）：")
        for m, u in missing_perm[:20]:
            gaps.append(f"  - `{m} {u}`")
    unused_comp = [c.get("component_name") for c in comps_db if c.get("component_name") not in used]
    if unused_comp:
        gaps.append(f"- **{len(unused_comp)} 个组件在代码里没人判断**（授了也没效果）：")
        for n in unused_comp[:20]:
            gaps.append(f"  - `{n}`")
    no_fe = [m.get("path") for m in menus if m.get("path") and m.get("path") not in fe_routes and m.get("parent_id")]
    if no_fe:
        gaps.append(f"- **{len(no_fe)} 个菜单没有前端路由**（点了会 404）：")
        for pth in no_fe[:20]:
            gaps.append(f"  - `{pth}`")
    orphan_menu = [pth for pth in fe_routes if pth.count("/") >= 2 and pth not in menu_paths and not pth.startswith("/publish/config/") and not pth.startswith("/publish/container/")]
    if orphan_menu:
        gaps.append(f"- **{len(orphan_menu)} 条前端路由没有菜单入口**（只能靠 URL 直达）：")
        for pth in orphan_menu[:20]:
            gaps.append(f"  - `{pth}`")
    if not gaps:
        gaps.append("- 无（四类检查均通过）")
    lines.extend(gaps)
    add("")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    doc = build()
    path = os.path.normpath(OUT)
    if args.check:
        if not os.path.exists(path):
            print(f"缺少 {path}，先跑 --write")
            return 1
        old = open(path, encoding="utf-8").read()
        # 时间戳不参与比对，否则每次都会“变化”
        strip = lambda t: re.sub(r"生成时间：[^\n]*", "", t)  # noqa: E731
        if strip(old) != strip(doc):
            print("系统地图与代码不一致，请重跑 gen-system-map.py --write")
            return 1
        print("系统地图与代码一致")
        return 0

    if args.write:
        open(path, "w", encoding="utf-8").write(doc)
        print(f"已写入 {path}")
    else:
        print(doc, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
