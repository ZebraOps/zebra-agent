#!/usr/bin/env python3
"""权限矩阵端到端验证：授权后是否真的按预期放行 / 拒绝。

做法：
  1. 用 admin 建 4 个临时用户：只读 / 运维 / 高危 / 无角色
  2. 逐条打接口，记录 HTTP 状态
  3. 与预期比对（预期里 403 = 必须拒绝；其它状态码 = 权限通过，业务错误不算失败）
  4. 输出矩阵 + 失败清单，最后删除临时用户

注意：写操作一律用「非法/不存在的资源」触发，避免真的改数据。
     期望「权限通过」时返回 400/404/500 都算通过，只有 403 算被拦。
"""
import json
import os
import random
import string
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:4120")
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "admin")

ALLOW = "ALLOW"   # 期望放行（任何非 403 都算过）
DENY = "DENY"     # 期望拒绝（必须 403）


def call(method, path, body=None, token=None, user=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    if user:
        h["X-User-Name"] = user
    req = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            return r.status, ""
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode() or "{}").get("message", "")
        except Exception:  # noqa: BLE001
            msg = ""
        return e.code, msg
    except Exception as e:  # noqa: BLE001
        return 0, str(e)[:60]


def login(u, p):
    st, _ = 0, ""
    req = urllib.request.Request(
        BASE + "/rbac/login/access-token",
        data=json.dumps({"username": u, "password": p}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())["data"]["token"]


def mkuser(admin_tok, role_id=None):
    name = "perm" + "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    pw = "Tmp" + "".join(random.choices(string.ascii_letters + string.digits, k=8)) + "9"
    payload = {
        "username": name,
        "nickname": name,
        "password": pw,
        "email": f"{name}@example.com",
        "status": "0",
        "superuser": "10",
    }
    if role_id:
        payload["role_ids"] = [role_id]
    code, msg = call("POST", "/rbac/users", payload, admin_tok)
    if code not in (200, 201):
        sys.exit(f"建用户失败 {name}: {code} {msg}")
    uid = None
    # 用户列表支持 page 参数；按用户名翻页找刚建的那个
    for q in ("/rbac/users?page=1&size=200", "/rbac/users?current=1&size=200"):
        try:
            users = json.loads(urllib.request.urlopen(urllib.request.Request(
                BASE + q, headers={"Authorization": "Bearer " + admin_tok}), timeout=20).read())["data"]["records"]
        except Exception:  # noqa: BLE001
            continue
        uid = next((u.get("user_id") or u.get("id") for u in users if u.get("username") == name), None)
        if uid:
            break
    if not uid:
        sys.exit(f"建用户失败：{name}")
    if role_id:
        call("POST", f"/rbac/roles/{role_id}/users", [uid], admin_tok)
    return name, pw, uid


# (标签, 方法, 路径, body, 只读, 运维, 高危, 无角色)
# 新建集群的冒烟载荷：必须是合法数据。之前这里 POST {}，服务端不校验，
# 每次跑权限矩阵都会在集群列表里留下一行名称为空的僵尸记录（删了还会再长）。
_PERMCHECK_NAME = "permcheck-%d" % int(time.time())
PERMCHECK_CLUSTER = {
    "name": _PERMCHECK_NAME,
    "api_server": "https://127.0.0.1:6443",
    "namespace": "default",
    "vendor": "test",
    "environment": "test",
}

def cleanup_permcheck_clusters(admin_token):
    """删掉本次冒烟造出来的集群，顺手清掉名称为空的僵尸记录，返回删掉条数。"""
    def _req(method, path):
        h = {"Authorization": "Bearer " + admin_token, "X-User-Name": "admin"}
        req = urllib.request.Request(BASE + path, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                return r.status, r.read().decode("utf-8", "ignore")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "ignore")
        except Exception:  # noqa: BLE001
            return 0, ""

    code, body = _req("GET", "/cicd/api/k8s/clusters?page=1&size=200")
    if code != 200:
        return -1
    try:
        recs = (json.loads(body or "{}").get("data") or {}).get("records") or []
    except Exception:  # noqa: BLE001
        return -1
    removed = 0
    for c in recs:
        name = (c.get("name") or "").strip()
        if name.startswith("permcheck-") or name == "":
            st, _ = _req("DELETE", "/cicd/api/k8s/clusters/%s" % c["id"])
            if st in (200, 204):
                removed += 1
    return removed


MATRIX = [
    ("集群列表", "GET", "/cicd/api/k8s/clusters", None, ALLOW, ALLOW, ALLOW, DENY),
    ("集群详情", "GET", "/cicd/api/k8s/clusters/1", None, ALLOW, ALLOW, ALLOW, DENY),
    ("新建集群", "POST", "/cicd/api/k8s/clusters", PERMCHECK_CLUSTER, DENY, ALLOW, ALLOW, DENY),
    ("删除集群(不存在)", "DELETE", "/cicd/api/k8s/clusters/999999", None, DENY, ALLOW, ALLOW, DENY),
    ("工作负载列表", "GET", "/cicd/api/k8s/clusters/1/workloads?namespace=default", None, ALLOW, ALLOW, ALLOW, DENY),
    ("节点列表", "GET", "/cicd/api/k8s/clusters/1/nodes", None, ALLOW, ALLOW, ALLOW, DENY),
    ("集群事件", "GET", "/cicd/api/k8s/clusters/1/events?limit=5", None, ALLOW, ALLOW, ALLOW, DENY),
    ("Pod 日志", "GET", "/cicd/api/k8s/clusters/1/pods/zebra-demo-79964c5c88-bvxdq/logs?namespace=default&tail=5", None, ALLOW, ALLOW, ALLOW, DENY),
    ("进入 Pod 终端(非升级请求)", "GET", "/cicd/api/k8s/clusters/1/pods/zebra-demo-79964c5c88-bvxdq/terminal", None, DENY, DENY, ALLOW, DENY),
    ("重启不存在的工作负载", "POST", "/cicd/api/k8s/clusters/1/workloads/Deployment/no-such-svc/restart?namespace=default", {}, DENY, ALLOW, ALLOW, DENY),
    ("节点列表", "GET", "/cicd/api/linux-machines", None, ALLOW, ALLOW, ALLOW, DENY),
    ("主机指标", "GET", "/cicd/api/linux-machines/1/metrics", None, ALLOW, ALLOW, ALLOW, DENY),
    ("节点 SSH 终端(非升级)", "GET", "/cicd/api/linux-machines/1/terminal", None, DENY, DENY, ALLOW, DENY),
    ("进入容器终端(非升级)", "GET", "/cicd/api/linux-machines/1/containers/abc/terminal", None, DENY, DENY, ALLOW, DENY),
    ("启停容器(不存在)", "POST", "/cicd/api/linux-machines/1/containers/abc/restart", {}, DENY, ALLOW, ALLOW, DENY),
    ("批量命令", "POST", "/cicd/api/linux-machines/batch-command", {"server_ids": [999999], "command": "true"}, DENY, DENY, ALLOW, DENY),
    ("审计日志", "GET", "/cicd/api/audit-logs?size=1", None, ALLOW, ALLOW, ALLOW, DENY),
    ("能力清单", "GET", "/cicd/api/authz/capabilities", None, ALLOW, ALLOW, ALLOW, DENY),
    ("镜像仓库列表", "GET", "/cicd/api/image-registries", None, ALLOW, ALLOW, ALLOW, DENY),
    ("镜像仓库新建", "POST", "/cicd/api/image-registries", {}, DENY, ALLOW, ALLOW, DENY),
]


def main():
    admin = login(ADMIN_USER, ADMIN_PASS)
    roles = json.loads(urllib.request.urlopen(urllib.request.Request(
        BASE + "/rbac/roles?current=1&size=100", headers={"Authorization": "Bearer " + admin}), timeout=20).read())["data"]["records"]
    by_name = {r.get("role_name"): r.get("role_id") or r.get("id") for r in roles}
    need = ["基础设施只读", "基础设施运维", "基础设施高危"]
    missing = [n for n in need if n not in by_name]
    if missing:
        sys.exit(f"缺少角色 {missing}，先跑 init-infra-perms.py")

    created = []
    users = {}
    for key, role_name in [("ro", "基础设施只读"), ("ops", "基础设施运维"), ("high", "基础设施高危"), ("none", None)]:
        n, p, uid = mkuser(admin, by_name.get(role_name) if role_name else None)
        users[key] = (n, login(n, p))
        created.append(uid)
    print("临时用户：" + "，".join(f"{k}={v[0]}" for k, v in users.items()))

    results, fails = [], []
    for label, method, path, body, exp_ro, exp_ops, exp_high, exp_none in MATRIX:
        row = {"label": label, "method": method}
        for key, exp in [("ro", exp_ro), ("ops", exp_ops), ("high", exp_high), ("none", exp_none)]:
            name, tok = users[key]
            code, msg = call(method, path, body, tok, name)
            ok = (code == 403) if exp == DENY else (code != 403)
            row[key] = (code, ok, msg)
            if not ok:
                fails.append(f"{label} / {key}: 期望 {exp}，实际 {code} {msg[:60]}")
        results.append(row)

    removed = cleanup_permcheck_clusters(admin)
    if removed:
        print(f"（已清理冒烟集群 {removed} 条）")

    print()
    print(f"{'接口':<26}{'只读':<14}{'运维':<14}{'高危':<14}{'无角色':<14}")
    print("-" * 82)
    for r in results:
        cells = []
        for k in ("ro", "ops", "high", "none"):
            code, ok, _ = r[k]
            cells.append(f"{code}{'' if ok else ' ✗'}")
        print(f"{r['label']:<26}{cells[0]:<14}{cells[1]:<14}{cells[2]:<14}{cells[3]:<14}")

    print()
    if fails:
        print(f"❌ 不符合预期 {len(fails)} 条：")
        for f in fails:
            print("   " + f)
    else:
        print("✅ 全部符合预期")

    for uid in created:
        call("DELETE", f"/rbac/users/{uid}", token=admin)
    print("临时用户已清理")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
