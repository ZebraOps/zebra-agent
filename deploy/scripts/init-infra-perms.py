#!/usr/bin/env python3
"""初始化「基础设施」的高危动作权限点与角色模板（幂等，可重复跑）。

背景：ZebraCICD 对终端 / 文件传输 / 容器启停 / 批量命令 做事前权限校验，
校验的是「用户是否有覆盖该 URI 的功能权限」。RBAC 里没有这些记录时，
非管理员即使被授予角色也用不了（前端连 /api/authz/capabilities 都拿不到）。

本脚本做三件事（都已存在则跳过）：
  1. 建 11 个功能点（9 个动作 + 能力清单 + 节点文件传输）
  2. 建 3 个角色模板：基础设施只读 / 基础设施运维 / 基础设施高危
  3. 把功能点分配给对应角色

用法：
  python init-infra-perms.py                       # 默认 http://127.0.0.1:4122
  BASE=http://127.0.0.1:4122 ADMIN_USER=admin ADMIN_PASS=*** python init-infra-perms.py
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:4122").rstrip("/")
# RBAC 直连（4122）时接口挂在 /api 下；经网关/边缘时是 /rbac。
# 脚本按 BASE 是否以 /rbac 结尾自动选前缀，默认直连。
API = "" if BASE.endswith("/rbac") else "/api"
USER = os.environ.get("ADMIN_USER", "admin")
PASSWORD = os.environ.get("ADMIN_PASS", "admin")
GROUP_NAME = "基础设施"


def call(method, path, body=None, token=None):
    url = BASE + path
    data = None
    headers = {"Content-Type": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        raise SystemExit(f"{method} {path} -> HTTP {e.code}: {raw[:300]}")


def login():
    r = call("POST", f"{API}/login/access-token", {"username": USER, "password": PASSWORD})
    return r["data"]["token"]


# 功能点：名称 -> (方法, URI)
FUNCTIONS = {
    "容器终端": ("GET", "/cicd/api/k8s/clusters/{id}/pods/{pod}/terminal"),
    "容器文件上传": ("POST", "/cicd/api/k8s/clusters/{id}/pods/{pod}/upload"),
    "容器文件下载": ("GET", "/cicd/api/k8s/clusters/{id}/pods/{pod}/download"),
    "重启工作负载": ("POST", "/cicd/api/k8s/clusters/{id}/workloads/{kind}/{name}/restart"),
    "小马诊断上下文": ("GET", "/cicd/api/k8s/clusters/{id}/diagnose-context"),
    "节点SSH终端": ("GET", "/cicd/api/linux-machines/{id}/terminal"),
    "进入容器终端": ("GET", "/cicd/api/linux-machines/{id}/containers/{cid}/terminal"),
    "容器启停重启": ("POST", "/cicd/api/linux-machines/{id}/containers/{cid}/{action}"),
    "节点文件上传": ("POST", "/cicd/api/linux-machines/{id}/upload"),
    "节点文件下载": ("GET", "/cicd/api/linux-machines/{id}/download"),
    "批量命令": ("POST", "/cicd/api/linux-machines/batch-command"),
    "高危能力清单": ("GET", "/cicd/api/authz/capabilities"),
}

# ── 接口级（第二层管控）────────────────────────────────────────────
# 命名以「接口-」开头，便于按前缀划分角色；GET 类算「查询」，其余按动作归类。
API_FUNCTIONS = {
    "接口-集群-查询": ("GET", "/cicd/api/k8s/clusters"),
    "接口-集群-详情": ("GET", "/cicd/api/k8s/clusters/{id}"),
    "接口-集群-创建": ("POST", "/cicd/api/k8s/clusters"),
    "接口-集群-更新": ("PUT", "/cicd/api/k8s/clusters/{id}"),
    "接口-集群-删除": ("DELETE", "/cicd/api/k8s/clusters/{id}"),
    "接口-集群-连接测试": ("POST", "/cicd/api/k8s/clusters/{id}/connect"),
    "接口-集群-命名空间": ("GET", "/cicd/api/k8s/clusters/{id}/namespaces"),
    "接口-集群-工作负载": ("GET", "/cicd/api/k8s/clusters/{id}/workloads"),
    "接口-集群-节点": ("GET", "/cicd/api/k8s/clusters/{id}/nodes"),
    "接口-集群-事件": ("GET", "/cicd/api/k8s/clusters/{id}/events"),
    "接口-集群-Pod列表": ("GET", "/cicd/api/k8s/clusters/{id}/workloads/{kind}/{name}/pods"),
    "接口-集群-Pod日志": ("GET", "/cicd/api/k8s/clusters/{id}/pods/{pod}/logs"),
    "接口-集群-Pod事件": ("GET", "/cicd/api/k8s/clusters/{id}/pods/{pod}/events"),
    "接口-集群-删除Pod": ("DELETE", "/cicd/api/k8s/clusters/{id}/pods/{namespace}/{name}"),
    "接口-节点-查询": ("GET", "/cicd/api/linux-machines"),
    "接口-节点-详情": ("GET", "/cicd/api/linux-machines/{id}"),
    "接口-节点-创建": ("POST", "/cicd/api/linux-machines"),
    "接口-节点-更新": ("PUT", "/cicd/api/linux-machines/{id}"),
    "接口-节点-删除": ("DELETE", "/cicd/api/linux-machines/{id}"),
    "接口-节点-连接测试": ("POST", "/cicd/api/linux-machines/{id}/connect"),
    "接口-节点-容器列表": ("GET", "/cicd/api/linux-machines/{id}/containers"),
    "接口-节点-容器日志": ("GET", "/cicd/api/linux-machines/{id}/containers/{cid}/logs"),
    "接口-节点-主机指标": ("GET", "/cicd/api/linux-machines/{id}/metrics"),
    "接口-镜像仓库-查询": ("GET", "/cicd/api/image-registries"),
    "接口-镜像仓库-创建": ("POST", "/cicd/api/image-registries"),
    "接口-镜像仓库-更新": ("PUT", "/cicd/api/image-registries/{id}"),
    "接口-镜像仓库-删除": ("DELETE", "/cicd/api/image-registries/{id}"),
    "接口-云服务商-查询": ("GET", "/cicd/api/vendors"),
    "接口-云服务商-创建": ("POST", "/cicd/api/vendors"),
    "接口-云服务商-更新": ("PUT", "/cicd/api/vendors/{id}"),
    "接口-云服务商-删除": ("DELETE", "/cicd/api/vendors/{id}"),
    "接口-开发语言-查询": ("GET", "/cicd/api/languages"),
    "接口-开发语言-创建": ("POST", "/cicd/api/languages"),
    "接口-开发语言-更新": ("PUT", "/cicd/api/languages/{id}"),
    "接口-开发语言-删除": ("DELETE", "/cicd/api/languages/{id}"),
    "接口-代码仓库-查询": ("GET", "/cicd/api/git-servers"),
    "接口-代码仓库-创建": ("POST", "/cicd/api/git-servers"),
    "接口-代码仓库-更新": ("PUT", "/cicd/api/git-servers/{id}"),
    "接口-代码仓库-删除": ("DELETE", "/cicd/api/git-servers/{id}"),
    "接口-审计-查询": ("GET", "/cicd/api/audit-logs"),
}

FUNCTIONS.update(API_FUNCTIONS)

# ── 小马的权限点（第三块：agent 控制面）────────────────────────────
# agent_api/auth.py 把每个权限点映射成一条**不存在的 URI**（/__agent_read…），
# 只用来在 functions 表里做授权，网关永远不会真的路由到它。
# 漏了的表现：非超管点开小马一律 403「缺少权限点 agent:read」。
AGENT_FUNCTIONS = {
    "agent:read": ("*", "/__agent_read"),
    "agent:incident:write": ("*", "/__agent_incident_write"),
    "agent:approval:decide": ("*", "/__agent_approval_decide"),
    "agent:model:write": ("*", "/__agent_model_write"),
    "agent:capability:write": ("*", "/__agent_capability_write"),
}
FUNCTIONS.update(AGENT_FUNCTIONS)

# 只给超级管理员的权限点：高危角色也不带（"*" 会全给，必须显式剔除）
AGENT_ADMIN_ONLY = ("agent:approval:decide", "agent:model:write", "agent:capability:write")

READ_SUFFIX = ("查询", "详情", "命名空间", "工作负载", "节点", "事件", "Pod列表",
               "Pod日志", "Pod事件", "容器列表", "容器日志", "主机指标")


def is_read(name: str) -> bool:
    return any(name.endswith(x) for x in READ_SUFFIX)


def pick(read=True, write=False, extra=()):
    out = []
    for n in FUNCTIONS:
        if n.startswith("接口-"):
            if is_read(n) and read:
                out.append(n)
            elif not is_read(n) and write:
                out.append(n)
        elif n in extra:
            out.append(n)
    return out


# 角色模板：角色名 -> 功能点名称列表（"*" 表示全部）
ROLES = {
    # 只读：能看列表/详情/日志/指标，不能改任何东西
    "基础设施只读": pick(read=True, write=False,
                    extra=["小马诊断上下文", "高危能力清单", "agent:read"]),
    # 运维：只读 + 增删改 + 连接测试 + 重启工作负载 + 容器启停
    "基础设施运维": pick(read=True, write=True,
                    extra=["小马诊断上下文", "高危能力清单", "重启工作负载", "容器启停重启",
                           "agent:read", "agent:incident:write"]),
    # 高危：全部（含终端、文件传输、批量命令）
    "基础设施高危": "*",
}


def main():
    token = login()
    print(f"登录成功：{USER} @ {BASE}")

    # 1) 分组
    groups = call("GET", f"{API}/groups?page=1&size=50", token=token).get("data") or {}
    glist = groups.get("records") or groups.get("list") or []
    group = next((g for g in glist if str(g.get("group_name", "")).strip() == GROUP_NAME), None)
    if not group:
        r = call("POST", f"{API}/groups", {"group_name": GROUP_NAME, "group_desc": "基础设施高危动作权限", "status": "0"}, token=token)
        group = r.get("data") or {}
        print(f"  新建分组：{GROUP_NAME} id={group.get('id') or group.get('group_id')}")
    gid = group.get("id") or group.get("group_id")
    if not gid:
        raise SystemExit("拿不到分组 ID，检查 /rbac/groups 返回结构")

    # 2) 功能点
    existing = call("GET", f"{API}/functions?page=1&size=500", token=token).get("data") or {}
    flist = existing.get("records") or existing.get("list") or []
    by_uri = {(f.get("method_type") or f.get("method"), f.get("uri")): f for f in flist}
    created = 0
    migrated = 0
    for name, (method, uri) in FUNCTIONS.items():
        key = (method, uri)
        if key in by_uri:
            continue
        # 同名功能点已存在但 URI 变了：直接改 URI（RBAC 分组内名字唯一，不能重复建）
        same_name = next((f for f in by_uri.values() if str(f.get("func_name", "")).strip() == name), None)
        if same_name:
            fid = same_name.get("id") or same_name.get("func_id")
            if fid:
                old_uri = same_name.get("uri")
                call("PUT", f"{API}/functions/{fid}", {"uri": uri}, token=token)
                same_name["uri"] = uri
                by_uri.pop((same_name.get("method_type"), old_uri), None)
                by_uri[key] = same_name
                migrated += 1
                continue
        # 兼容老版本脚本：URI 存成 /api/... 的先改造成网关路径
        legacy = (method, uri.replace("/cicd", "", 1))
        if legacy in by_uri:
            f = by_uri[legacy]
            fid = f.get("id") or f.get("func_id")
            if fid:
                call("PUT", f"{API}/functions/{fid}", {"uri": uri}, token=token)
                f["uri"] = uri
                by_uri[key] = f
                migrated += 1
                continue
        r = call("POST", f"{API}/functions",
                 {"func_name": name, "uri": uri, "method_type": method, "status": "0", "group_id": gid},
                 token=token)
        f = r.get("data") or {}
        by_uri[key] = f
        created += 1
        print(f"  + 功能点 {name}  {method} {uri}")
    print(f"功能点：新建 {created} 个，迁移 {migrated} 个，已存在 {len(FUNCTIONS) - created - migrated} 个")

    # 3) 角色模板 + 授权
    roles = call("GET", f"{API}/roles?page=1&size=200", token=token).get("data") or {}
    rlist = roles.get("records") or roles.get("list") or []
    by_name = {r.get("role_name"): r for r in rlist}

    for role_name, funcs in ROLES.items():
        role = by_name.get(role_name)
        if not role:
            r = call("POST", f"{API}/roles",
                     {"role_name": role_name, "role_desc": f"基础设施权限模板：{role_name}", "status": "0", "group_id": gid},
                     token=token)
            role = r.get("data") or {}
            print(f"  + 角色 {role_name} id={role.get('id') or role.get('role_id')}")
        rid = role.get("id") or role.get("role_id")
        if not rid:
            print(f"  ! 角色 {role_name} 拿不到 ID，跳过授权")
            continue

        names = ([n for n in FUNCTIONS if n not in AGENT_ADMIN_ONLY]
                 if funcs == "*" else funcs)
        ids = []
        for n in names:
            m, u = FUNCTIONS[n]
            f = by_uri.get((m, u)) or {}
            fid = f.get("id") or f.get("func_id")
            if fid:
                ids.append(fid)
        if not ids:
            continue
        # 已分配的先读出来，做并集，避免重复调用报错
        cur = call("GET", f"{API}/roles/{rid}/functions", token=token).get("data") or []
        cur_ids = {x.get("id") or x.get("func_id") for x in cur}
        todo = [i for i in ids if i not in cur_ids]
        if todo:
            call("POST", f"{API}/roles/{rid}/functions", todo, token=token)
            print(f"  → {role_name} 追加 {len(todo)} 个功能点")

    print("\n完成。给用户授权方式：RBAC → 授权管理，把角色授给用户/用户组。")
    print("注意：任何要用基础设施操作权限的角色，都必须包含「高危能力清单」这一项，")
    print("      否则前端拿不到能力清单，按钮会全部隐藏（fail-closed）。")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        print(f"失败：{e}")
        sys.exit(1)
