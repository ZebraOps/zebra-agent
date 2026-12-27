# -*- coding: utf-8 -*-
"""从源码抽取真实路由清单 -> routes_actual.yaml + 权限点草案（P0-3/P1-1 的原料）

用法: python extract_routes.py <zebraops_root> <out_yaml>
"""
import json
import os
import re
import sys

ROOT = sys.argv[1] if len(sys.argv) > 1 else "F:/code/zebraops"
OUT = sys.argv[2] if len(sys.argv) > 2 else "F:/code/ZebraAgent/contracts/routes_actual.yaml"

ACTION_ORDER = ["list", "get", "create", "update", "delete", "sync", "exec", "connect", "other"]


def rbac_routes():
    base = os.path.join(ROOT, "ZebraRBAC", "app", "api", "v1", "endpoints")
    router = open(os.path.join(ROOT, "ZebraRBAC", "app", "api", "v1", "router.py"), encoding="utf-8").read()
    prefixes = dict(re.findall(r'include_router\(\s*(\w+)\.router,\s*prefix="([^"]+)"', router))
    # 应用级前缀：app.include_router(api_router, prefix="/api")，漏了它会和真实路径对不上
    main_py = open(os.path.join(ROOT, "ZebraRBAC", "app", "main.py"), encoding="utf-8").read()
    app_prefix = ""
    for line in main_py.splitlines():
        if "include_router(api_router" in line and "prefix=" in line:
            found = re.search(r'prefix=["\']([^"\']+)', line)
            if found:
                app_prefix = found.group(1)
            break
    out = []
    for fn in sorted(os.listdir(base)):
        if not fn.endswith(".py") or fn == "__init__.py":
            continue
        mod = fn[:-3]
        prefix = prefixes.get(mod, "/" + mod)
        src = open(os.path.join(base, fn), encoding="utf-8").read()
        for method, path in re.findall(r'@router\.(get|post|put|patch|delete)\(\s*["\']([^"\']*)', src):
            full = (app_prefix + prefix + path).replace("//", "/")
            out.append(dict(svc="rbac", method=method.upper(), path=full,
                            source=f"app/api/v1/endpoints/{fn}"))
    return out


def _go_file_routes(path, svc, base):
    """解析一个 Go 文件里的 gin 路由（支持嵌套 Group 前缀，按源码顺序生效）。"""
    src = open(path, encoding="utf-8", errors="ignore").read()
    events = []
    # name, parent, path  ->  var 名与父 var 名都要保留，否则嵌套组会丢前缀
    for m in re.finditer(r'(\w+)\s*:?=\s*(\w+)\.Group\("([^"]+)"\)', src):
        events.append((m.start(), "group", m.group(1), m.group(2), m.group(3)))
    for m in re.finditer(r'\.(GET|POST|PUT|PATCH|DELETE)\(\s*"([^"]*)"', src):
        events.append((m.start(), "route", m.group(1), None, m.group(2)))
    events.sort()
    groups, varmap, out = [], {"r": ""}, []
    for pos, kind, name, parent, gpath in events:
        if kind == "group":
            varmap[name] = varmap.get(parent, "") + gpath
            groups.append((pos, varmap[name]))
    for pos, kind, method, _parent, rpath in events:
        if kind != "route":
            continue
        prefix = ""
        for gpos, gprefix in groups:
            if gpos < pos:
                prefix = gprefix
        full = (prefix + "/" + rpath).replace("//", "/")
        full = "/" + full.strip("/") if full.strip("/") else "/"
        out.append(dict(svc=svc, method=method.upper(), path=full,
                        source=os.path.relpath(path, base).replace("\\", "/")))
    return out


def cicd_routes():
    base = os.path.join(ROOT, "ZebraCICD", "internal", "api")
    out = []
    for fn in sorted(os.listdir(base)):
        if fn.endswith(".go"):
            out += _go_file_routes(os.path.join(base, fn), "cicd", os.path.join(ROOT, "ZebraCICD"))
    return out


def gateway_routes():
    base = os.path.join(ROOT, "ZebraGateway")
    out = []
    p = os.path.join(base, "main.go")
    if os.path.exists(p):
        out += _go_file_routes(p, "gateway", base)
    return out


def _fastapi_app_routes(repo_dir: str, svc: str, api_prefix: str) -> list[dict]:
    """抽取单文件 FastAPI (@app.get/post/put/patch/delete) 的业务路由。"""
    main_py = os.path.join(ROOT, repo_dir, "app", "main.py")
    if not os.path.exists(main_py):
        return []
    src = open(main_py, encoding="utf-8").read()
    out = []
    for method, path in re.findall(r'@app\.(get|post|put|patch|delete)\(\s*["\']([^"\']+)', src):
        if not path.startswith(api_prefix):
            continue
        out.append(dict(svc=svc, method=method.upper(), path=path, source="app/main.py"))
    return out


def alert_routes():
    return _fastapi_app_routes("ZebraAlert", "alert", "/alert/api/")


def job_routes():
    return _fastapi_app_routes("ZebraJob", "job", "/job/api/")


def action_of(method, path, svc=""):
    last = [s for s in path.split("/") if s and not s.startswith(":") and not s.startswith("{")]
    tail = last[-1] if last else ""
    has_param = bool(re.search(r'[:{][A-Za-z_]+', path))
    if svc in ("alert", "job") and tail in (
        "ack", "ack-batch", "silence", "silence-batch", "close", "run",
        "preview", "infer", "silence-draft", "lookup", "calendar", "assign",
    ):
        return tail.replace("-", "_")
    # 尾部动词段优先（enable/disable/reload/connect/sync/exec/attach/test）
    if tail in ("enable", "disable", "reload", "connect", "sync", "exec", "attach", "test"):
        return tail
    if method == "GET":
        return "get" if has_param else "list"
    if method == "DELETE":
        return "delete"
    if method in ("PUT", "PATCH"):
        return "update"
    return "create"


def risk_of(method, path, action, svc=""):
    if svc in ("alert", "job") and action in ("preview", "infer", "silence_draft"):
        return "read"
    if action in ("exec",):
        return "destructive"
    if method == "DELETE":
        return "destructive"
    if method in ("POST", "PUT", "PATCH"):
        return "write"
    return "read"


def resource_of(path, svc=""):
    """perm 的命名空间：取路径里前两个"名词"段（跳过动词与参数）。

    /roles/{id}/menus        -> roles:menus      （不是 menus —— 归属错了会导致越权授权）
    /api/k8s/clusters/:id    -> k8s:clusters
    /api/applications/:id    -> applications
    /alert/api/alerts/{id}   -> alerts           （剥离服务前缀 alert/api）
    """
    parts = [s for s in path.split("/") if s and not s.startswith(":") and not s.startswith("{")]
    if svc in ("alert", "job") and parts and parts[0] == svc:
        parts = parts[1:]
    parts = [p for p in parts if p not in ("api", "v1")]
    verbs = {"list", "sync", "connect", "test", "exec", "attach", "tree", "swagger-token",
             "access-token", "refresh-token", "getUserRoutes", "health"}
    if svc in ("alert", "job"):
        verbs = verbs | {"run", "close", "preview", "infer", "lookup"}
    nouns = [p.replace("-", "_") for p in parts if p not in verbs]
    if not nouns:
        return "root"
    return ":".join(nouns[:2])


def main():
    rows = rbac_routes() + cicd_routes() + gateway_routes() + alert_routes() + job_routes()
    seen = set()
    final = []
    for r in rows:
        if r["path"] == "/metrics":
            continue
        key = (r["svc"], r["method"], r["path"])
        if key in seen:
            continue
        seen.add(key)
        svc = r["svc"]
        act = action_of(r["method"], r["path"], svc)
        res = resource_of(r["path"], svc)
        r["action"] = act
        r["risk"] = risk_of(r["method"], r["path"], act, svc)
        r["perm"] = f'{svc}:{res}:{act}'
        final.append(r)

    by_svc = {}
    for r in final:
        by_svc.setdefault(r["svc"], []).append(r)

    all_svcs = ("rbac", "cicd", "gateway", "alert", "job")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("# 自动抽取（extract_routes.py），勿手改；改名/新增路由请重跑\n")
        f.write("routes:\n")
        for svc in all_svcs:
            f.write(f"  # ---- {svc}: {len(by_svc.get(svc, []))} 条 ----\n")
            for r in sorted(by_svc.get(svc, []), key=lambda x: (x["path"], x["method"])):
                f.write(f'  - {{svc: {svc}, method: {r["method"]}, path: "{r["path"]}", '
                        f'perm: "{r["perm"]}", risk: "{r["risk"]}", action: "{r["action"]}", '
                        f'source: "{r["source"]}"}}\n')

    print(f"total routes: {len(final)}")
    for svc in all_svcs:
        rs = by_svc.get(svc, [])
        risk = {}
        for r in rs:
            risk[r["risk"]] = risk.get(r["risk"], 0) + 1
        print(f"  {svc}: {len(rs)}  风险分布 {risk}")
    # 权限点去重
    perms = sorted({r["perm"] for r in final})
    print(f"distinct perm keys: {len(perms)}")
    print("destructive 清单:")
    for r in final:
        if r["risk"] == "destructive":
            print(f'   {r["method"]:<6} {r["path"]:<45} {r["perm"]}')
    print("written ->", OUT)


if __name__ == "__main__":
    main()
