#!/usr/bin/env python3
"""给「基础设施」三档角色补齐界面层授权：菜单 + 组件 + 拉路由的接口权限。

背景（实测发现）：只给 functions（接口）是不够的。用户登录后：
  - menus.data = {}          → 侧边栏什么都没有
  - /rbac/route/getUserRoutes → 403（连菜单列表都拉不到）
  - permissions.components = 0 → 按钮全隐藏
表现就是「授权了但一片空白」。

本脚本做（幂等）：
  1. 建两个缺失的功能点：GET /rbac/route/{action}、GET /rbac/route/getUserRoutes
  2. 把「首页 + 发布中心 + 基础设施」菜单分配给三档角色
  3. 按档位分配组件：只读=查看类，运维=查看+增删改，高危=全部
  4. 打印每个角色最终的 菜单/组件/接口 数量

用法：
  python init-infra-role-ui.py                     # 直连 4122
  BASE=http://127.0.0.1:4120 python init-infra-role-ui.py   # 经网关
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:4122").rstrip("/")
API = "" if BASE.endswith("/rbac") else "/api"
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "admin")

# 角色 -> 菜单路径。
# 只有 ROOT_MENUS 里的路径会「自动带全部子菜单」——不能对 /agent 这么做，
# 否则会把「能力管理/模型配置」也一起发下去（那两项属于超管）。
ROOT_MENUS = {"/home", "/infra", "/publish"}
ROLE_MENUS = {
    "基础设施只读": ["/home", "/infra", "/publish", "/agent", "/agent/console", "/agent/topology"],
    "基础设施运维": ["/home", "/infra", "/publish", "/agent", "/agent/console", "/agent/topology",
                     "/agent/approvals"],
    "基础设施高危": ["/home", "/infra", "/publish", "/agent", "/agent/console", "/agent/topology",
                     "/agent/approvals"],
}

# 小马那一组菜单如果库里没有就建出来（新环境一次起对）。
# 顺序：父在前，子在后；parent 用路径引用，落库时换成 menu_id。
AGENT_MENUS = [
    {"menu_name": "智能运维", "path": "/agent", "parent": None, "icon": "mdi:robot-outline", "order_num": 90},
    {"menu_name": "事件中心", "path": "/agent/console", "parent": "/agent", "icon": "mdi:timeline-clock-outline", "order_num": 1},
    {"menu_name": "审批中心", "path": "/agent/approvals", "parent": "/agent", "icon": "mdi:clipboard-check-outline", "order_num": 2},
    {"menu_name": "系统架构", "path": "/agent/topology", "parent": "/agent", "icon": "mdi:transit-connection-variant", "order_num": 3},
    {"menu_name": "能力管理", "path": "/agent/capabilities", "parent": "/agent", "icon": "mdi:puzzle-outline", "order_num": 4},
    {"menu_name": "模型配置", "path": "/agent/models", "parent": "/agent", "icon": "mdi:robot-outline", "order_num": 5},
]

# 角色 -> 组件（None 表示全部）
ROLE_COMPONENTS = {
    "基础设施只读": [
        "infra_linux_metrics",
        "infra_k8s_pod_logs", "infra_k8s_pod_events", "infra_k8s_pod_diagnose",
        "infra_k8s_workload_view", "infra_k8s_node_view", "infra_k8s_event_view",
    ],
    "基础设施运维": [
        "infra_linux_add", "infra_linux_edit", "infra_linux_delete", "infra_linux_test",
        "infra_linux_metrics",
        "infra_k8s_add", "infra_k8s_edit", "infra_k8s_delete", "infra_k8s_test",
        "infra_k8s_pod_logs", "infra_k8s_pod_events", "infra_k8s_pod_diagnose",
        "infra_k8s_workload_view", "infra_k8s_workload_restart",
        "infra_k8s_node_view", "infra_k8s_event_view",
        "infra_git_add", "infra_git_edit", "infra_git_delete", "infra_git_test", "infra_git_sync",
        "infra_registry_add", "infra_registry_edit", "infra_registry_delete",
        "infra_vendor_add", "infra_vendor_edit", "infra_vendor_delete",
        "infra_language_add", "infra_language_edit", "infra_language_delete",
    ],
    "基础设施高危": None,  # 全部组件
}

EXTRA_FUNCTIONS = [
    {"func_name": "获取前端路由(子路径)", "uri": "/rbac/route/{action}", "method_type": "GET", "group_name": "功能管理"},
    {"func_name": "获取用户路由", "uri": "/rbac/route/getUserRoutes", "method_type": "GET", "group_name": "功能管理"},
    {"func_name": "获取授权信息(用户)", "uri": "/rbac/authorization", "method_type": "GET", "group_name": "功能管理"},
]


def call(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    try:
        with urllib.request.urlopen(urllib.request.Request(BASE + path, data=data, headers=h, method=method), timeout=60) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        raise SystemExit(f"{method} {path} -> HTTP {e.code}: {raw[:220]}")


def list_all(path):
    out, page = [], 1
    while page <= 20:
        sep = "&" if "?" in path else "?"
        d = call("GET", f"{path}{sep}current={page}&size=200", token=TOKEN).get("data") or {}
        recs = d.get("records") or d.get("list") or []
        out.extend(recs)
        if len(recs) < 200:
            break
        page += 1
    return out


TOKEN = ""

def as_list(data):
    """RBAC 的 {role}/menus、{role}/components 返回的是纯 list，
    列表型接口返回的是 {records:[...]}——两种都要能吃。"""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("records") or data.get("list") or []
    return []




def main():
    global TOKEN
    TOKEN = call("POST", f"{API}/login/access-token", {"username": ADMIN_USER, "password": ADMIN_PASS})["data"]["token"]
    print(f"登录成功 @ {BASE}")

    # 1) 接口功能点
    call("POST", f"{API}/functions/sync", EXTRA_FUNCTIONS, TOKEN)
    funcs = list_all(f"{API}/functions")
    func_by_uri = {(f.get("method_type"), f.get("uri")): f.get("func_id") for f in funcs}
    print(f"功能点：共 {len(funcs)} 个")

    # 2) 菜单
    menus = list_all(f"{API}/menus")
    menu_by_path = {m.get("path"): m.get("menu_id") for m in menus if m.get("path")}
    created_menus = 0
    for spec in AGENT_MENUS:
        if spec["path"] in menu_by_path:
            continue
        body = {"menu_name": spec["menu_name"], "path": spec["path"], "status": "0",
                "order_num": spec["order_num"], "icon": spec["icon"]}
        if spec["parent"]:
            pid = menu_by_path.get(spec["parent"])
            if not pid:
                print(f"  ! 父菜单 {spec['parent']} 不存在，跳过 {spec['path']}")
                continue
            body["parent_id"] = pid
        r = call("POST", f"{API}/menus", body, TOKEN).get("data") or {}
        mid = r.get("menu_id") or r.get("id")
        if mid:
            menu_by_path[spec["path"]] = mid
            menus.append({"menu_id": mid, "path": spec["path"], "parent_id": body.get("parent_id")})
            created_menus += 1
            print(f"  + 菜单 {spec['menu_name']} {spec['path']} id={mid}")
    print(f"菜单：共 {len(menus)} 个（本次新建 {created_menus} 个）")

    # 3) 组件
    comps = list_all(f"{API}/components")
    comp_by_name = {c.get("component_name"): c.get("component_id") for c in comps}
    print(f"组件：共 {len(comps)} 个")

    # 4) 角色
    roles = list_all(f"{API}/roles")
    role_by_name = {r.get("role_name"): r.get("role_id") for r in roles}

    for role_name, paths in ROLE_MENUS.items():
        rid = role_by_name.get(role_name)
        if not rid:
            print(f"  ! 角色不存在：{role_name}（先跑 init-infra-perms.py）")
            continue

        # 菜单：路径本身 + 其下所有子菜单
        ids = set()
        for p in paths:
            mid = menu_by_path.get(p)
            if mid:
                ids.add(mid)
                if p in ROOT_MENUS:   # 只有大块菜单才自动带上所有子菜单
                    ids.update(m.get("menu_id") for m in menus if m.get("parent_id") == mid)
        cur_ids = {m.get("menu_id") for m in as_list(call("GET", f"{API}/roles/{rid}/menus?current=1&size=500", token=TOKEN).get("data"))}
        todo = sorted(i for i in ids if i not in cur_ids)
        if todo:
            call("POST", f"{API}/roles/{rid}/menus", todo, TOKEN)

        # 组件
        wanted = ROLE_COMPONENTS[role_name]
        cids = ([c.get("component_id") for c in comps]
                if wanted is None else [comp_by_name.get(n) for n in wanted if comp_by_name.get(n)])
        curc_ids = {x.get("component_id") for x in as_list(call("GET", f"{API}/roles/{rid}/components?current=1&size=500", token=TOKEN).get("data"))}
        todo_c = sorted(i for i in cids if i and i not in curc_ids)
        if todo_c:
            call("POST", f"{API}/roles/{rid}/components", todo_c, TOKEN)

        # 接口：补路由相关（含 /rbac/route/{action}）
        fids = [func_by_uri.get(("GET", "/rbac/route/{action}")), func_by_uri.get(("GET", "/rbac/route/getUserRoutes"))]
        curf_ids = {x.get("func_id") for x in as_list(call("GET", f"{API}/roles/{rid}/functions", token=TOKEN).get("data"))}
        todo_f = [i for i in fids if i and i not in curf_ids]
        if todo_f:
            call("POST", f"{API}/roles/{rid}/functions", todo_f, TOKEN)

        # 汇总
        mc = len(as_list(call("GET", f"{API}/roles/{rid}/menus?current=1&size=500", token=TOKEN).get("data")))
        cc = len(as_list(call("GET", f"{API}/roles/{rid}/components?current=1&size=500", token=TOKEN).get("data")))
        fc = len(as_list(call("GET", f"{API}/roles/{rid}/functions", token=TOKEN).get("data")))
        print(f"  {role_name}: 菜单 {mc} · 组件 {cc} · 接口 {fc}")

    print("\n完成。用普通账号登录后应能看到 首页 / 发布中心 / 基础设施 三块菜单。")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        print(f"失败：{e}")
        sys.exit(1)
