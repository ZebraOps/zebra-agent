#!/usr/bin/env python3
"""权限冒烟测试：接口矩阵 + 界面（菜单/按钮）一次跑完。

为什么要有这个：权限有三层（接口 / 菜单 / 组件），任何一层漏了，
表现都是「授权了但用不了」或「越权能用」，而且很难一眼看出来。
改权限相关代码后跑一遍这个脚本，出的是矩阵报告而不是“感觉没问题”。

用法：
  python deploy/scripts/verify-perm-all.py            # 自动拉起无头 Chrome
  python deploy/scripts/verify-perm-all.py --no-ui    # 只跑接口矩阵

退出码：0 全过；1 有不符合预期的点。
"""
import argparse
import json
import os
import random
import string
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:4120")
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "admin")
CDP_PORT = int(os.environ.get("CDP_PORT", "9333"))
ALLOW, DENY = "ALLOW", "DENY"


def call(method, path, body=None, token=None, user=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    if user:
        h["X-User-Name"] = user
    try:
        with urllib.request.urlopen(urllib.request.Request(BASE + path, data=data, headers=h, method=method), timeout=45) as r:
            return r.status, ""
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode() or "{}").get("message", "")
        except Exception:  # noqa: BLE001
            msg = ""
        return e.code, msg
    except Exception as e:  # noqa: BLE001
        return 0, str(e)[:60]


def callj(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    with urllib.request.urlopen(urllib.request.Request(BASE + path, data=data, headers=h, method=method), timeout=45) as r:
        return json.loads(r.read().decode() or "{}")


def login(u, p):
    return callj("POST", "/rbac/login/access-token", {"username": u, "password": p})["data"]["token"]


def list_users(tok):
    d = callj("GET", "/rbac/users?page=1&size=200", token=tok).get("data") or {}
    return d.get("records") or []


def mkuser(admin_tok, role_id, tag):
    name = tag + "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    pw = "Tmp" + "".join(random.choices(string.ascii_letters + string.digits, k=8)) + "9"
    payload = {
        "username": name, "nickname": name, "password": pw,
        "email": f"{name}@example.com", "status": "0", "superuser": "10",
        # 显式空数组 = 真·无角色账号。省略 role_ids 会被 RBAC 兜底成「基础设施只读」，
        # 那样这个用户就不是「无权限」而是「只读」，整个矩阵的最后一行全部失真。
        "role_ids": [role_id] if role_id else [],
    }
    st, msg = call("POST", "/rbac/users", payload, admin_tok)
    if st not in (200, 201):
        raise SystemExit(f"建用户失败 {name}: {st} {msg}")
    uid = next((u.get("user_id") for u in list_users(admin_tok) if u.get("username") == name), None)
    return {"name": name, "pw": pw, "uid": uid, "tok": login(name, pw)}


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
    ("节点视图", "GET", "/cicd/api/k8s/clusters/1/nodes", None, ALLOW, ALLOW, ALLOW, DENY),
    ("集群事件", "GET", "/cicd/api/k8s/clusters/1/events?limit=5", None, ALLOW, ALLOW, ALLOW, DENY),
    ("Pod 日志", "GET", "/cicd/api/k8s/clusters/1/pods/zebra-demo-79964c5c88-bvxdq/logs?namespace=default&tail=5", None, ALLOW, ALLOW, ALLOW, DENY),
    ("Pod 终端", "GET", "/cicd/api/k8s/clusters/1/pods/zebra-demo-79964c5c88-bvxdq/terminal", None, DENY, DENY, ALLOW, DENY),
    ("重启工作负载", "POST", "/cicd/api/k8s/clusters/1/workloads/Deployment/no-such/restart?namespace=default", {}, DENY, ALLOW, ALLOW, DENY),
    ("节点列表", "GET", "/cicd/api/linux-machines", None, ALLOW, ALLOW, ALLOW, DENY),
    ("主机指标", "GET", "/cicd/api/linux-machines/1/metrics", None, ALLOW, ALLOW, ALLOW, DENY),
    ("节点终端", "GET", "/cicd/api/linux-machines/1/terminal", None, DENY, DENY, ALLOW, DENY),
    ("容器终端", "GET", "/cicd/api/linux-machines/1/containers/abc/terminal", None, DENY, DENY, ALLOW, DENY),
    ("启停容器(不存在)", "POST", "/cicd/api/linux-machines/1/containers/abc/restart", {}, DENY, ALLOW, ALLOW, DENY),
    ("批量命令", "POST", "/cicd/api/linux-machines/batch-command", {"server_ids": [999999], "command": "true"}, DENY, DENY, ALLOW, DENY),
    ("审计日志", "GET", "/cicd/api/audit-logs?size=1", None, ALLOW, ALLOW, ALLOW, DENY),
    ("能力清单", "GET", "/cicd/api/authz/capabilities", None, ALLOW, ALLOW, ALLOW, DENY),
    ("镜像仓库列表", "GET", "/cicd/api/image-registries", None, ALLOW, ALLOW, ALLOW, DENY),
    ("镜像仓库新建", "POST", "/cicd/api/image-registries", {}, DENY, ALLOW, ALLOW, DENY),
    ("拉取前端路由", "GET", "/rbac/route/getUserRoutes", None, ALLOW, ALLOW, ALLOW, ALLOW),
]


def run_api(users, admin_tok):
    rows, fails = [], []
    for label, method, path, body, *exp in MATRIX:
        row = {"label": label}
        for key, want in zip(("ro", "ops", "high", "none"), exp):
            code, msg = call(method, path, body, users[key]["tok"], users[key]["name"])
            ok = (code == 403) if want == DENY else (code != 403)
            row[key] = (code, ok)
            if not ok:
                fails.append(f"[接口] {label} / {key}: 期望 {want}，实际 {code} {msg[:50]}")
        rows.append(row)

    # 无角色用户能拉路由，但拉到的必须是空 —— 这才是「没权限」的正确形态
    try:
        d = callj("GET", "/rbac/route/getUserRoutes", token=users["none"]["tok"]).get("data") or {}
        routes = d.get("routes") or d.get("menus") or []
        if routes:
            fails.append(f"[接口] 无角色用户拿到了 {len(routes)} 条前端路由（应为空）")
    except Exception as e:  # noqa: BLE001
        fails.append(f"[接口] 无角色用户拉取路由失败：{e}")

    print()
    print(f"{'接口':<24}{'只读':<10}{'运维':<10}{'高危':<10}{'无角色':<10}")
    print("-" * 66)
    for r in rows:
        cells = [f"{r[k][0]}{'' if r[k][1] else ' ✗'}" for k in ("ro", "ops", "high", "none")]
        print(f"{r['label']:<24}{cells[0]:<10}{cells[1]:<10}{cells[2]:<10}{cells[3]:<10}")

    # 冒烟会真的建集群，跑完必须收走，否则列表里会累积 permcheck-* 与空名脏行
    removed = cleanup_permcheck_clusters(admin_tok)
    if removed:
        print(f"（已清理冒烟集群 {removed} 条）")
    return fails


def ensure_chrome():
    """连不上 CDP 就自己拉一个无头 Chrome，返回 (pw_browser, proc_or_None)"""
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    try:
        return pw, pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}"), None
    except Exception:  # noqa: BLE001
        exe = os.environ.get(
            "CHROME_PATH",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        )
        profile = os.path.join(os.environ.get("TEMP", "."), "chrome-permtest")
        proc = subprocess.Popen(
            [exe, f"--remote-debugging-port={CDP_PORT}", f"--user-data-dir={profile}",
             "--headless=new", "--no-first-run", "--disable-gpu", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(30):
            time.sleep(1)
            try:
                return pw, pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}"), proc
            except Exception:  # noqa: BLE001
                continue
        raise SystemExit("Chrome 起不来（检查 CHROME_PATH / 端口占用）")


def run_ui(users, admin_tok):
    fails = []
    pw, browser, proc = ensure_chrome()
    try:
        page = browser.contexts[0].new_page()
        page.set_viewport_size({"width": 1600, "height": 1000})
        for key, label in (("ro", "只读"), ("high", "高危")):
            user = users[key]
            ui = callj("GET", "/rbac/authorization", token=user["tok"])["data"]
            page.goto(f"{BASE}/login", wait_until="domcontentloaded")
            page.evaluate(
                "([t,u]) => { localStorage.clear(); localStorage.setItem('zebra_admin_token', JSON.stringify(t)); localStorage.setItem('zebra_admin_userInfo', JSON.stringify(u)); }",
                [user["tok"], ui],
            )
            page.goto(f"{BASE}/home", wait_until="networkidle")
            page.wait_for_timeout(3500)
            menus = page.evaluate("() => [...document.querySelectorAll('.ant-menu-item, .ant-menu-submenu-title')].map(e=>e.innerText.trim()).filter(Boolean)")
            page.goto(f"{BASE}/infra/linux", wait_until="networkidle")
            page.wait_for_timeout(3000)
            btns = page.evaluate("() => [...document.querySelectorAll('.ant-table-tbody tr.ant-table-row')].slice(0,1).flatMap(tr=>[...tr.lastElementChild.querySelectorAll('button')].map(b=>b.innerText.trim()||'icon'))")
            has_batch = page.evaluate("() => [...document.querySelectorAll('button')].some(b=>b.innerText.trim()==='批量执行')")
            print(f"{label}：菜单={menus} 行内={btns} 批量执行={has_batch}")

            for must in ("首页", "基础设施"):
                if must not in menus:
                    fails.append(f"[界面] {label} 缺菜单「{must}」")
            if key == "ro":
                for bad in ("测试", "编辑", "删除"):
                    if bad in btns:
                        fails.append(f"[界面] 只读用户看到了「{bad}」按钮")
                if has_batch:
                    fails.append("[界面] 只读用户看到了「批量执行」")
                if "icon" in btns:
                    fails.append("[界面] 只读用户看到了终端图标按钮")
            else:
                for must in ("测试", "编辑", "删除"):
                    if must not in btns:
                        fails.append(f"[界面] 高危用户缺按钮「{must}」")
                if not has_batch:
                    fails.append("[界面] 高危用户看不到「批量执行」")
        page.close()
    finally:
        try:
            browser.close()
        except Exception:  # noqa: BLE001
            pass
        pw.stop()
        if proc:
            proc.terminate()
    return fails


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-ui", action="store_true", help="只跑接口矩阵")
    args = ap.parse_args()

    admin = login(ADMIN_USER, ADMIN_PASS)
    roles = callj("GET", "/rbac/roles?current=1&size=100", token=admin)["data"]["records"]
    by_name = {r.get("role_name"): (r.get("role_id") or r.get("id")) for r in roles}
    for n in ("基础设施只读", "基础设施运维", "基础设施高危"):
        if n not in by_name:
            raise SystemExit(f"缺少角色 {n}，先跑 init-infra-perms.py + init-infra-role-ui.py")

    users = {
        "ro": mkuser(admin, by_name["基础设施只读"], "svro"),
        "ops": mkuser(admin, by_name["基础设施运维"], "svops"),
        "high": mkuser(admin, by_name["基础设施高危"], "svhigh"),
        "none": mkuser(admin, None, "svnone"),
    }
    print("临时用户：" + "、".join(f"{k}={v['name']}" for k, v in users.items()))

    fails = run_api(users, admin)
    if not args.no_ui:
        fails += run_ui(users, admin)

    for u in users.values():
        if u.get("uid"):
            call("DELETE", f"/rbac/users/{u['uid']}", token=admin)
    print("临时用户已清理")

    print()
    if fails:
        print(f"❌ {len(fails)} 处不符合预期：")
        for f in fails:
            print("   " + f)
        return 1
    print("✅ 接口层 + 界面层全部符合预期")
    return 0


if __name__ == "__main__":
    sys.exit(main())
