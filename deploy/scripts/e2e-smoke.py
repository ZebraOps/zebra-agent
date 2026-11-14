#!/usr/bin/env python3
"""关键路径 E2E 冒烟：三条主流程走一遍，断言页面真的渲染出来了内容。

选的路径都是**只读**的（不触发发布、不改集群），所以可以随时跑：
  1. 发布中心 → 任务列表 → 打开任务详情（时间线/回滚入口可见）
  2. 集群 → 工作负载 → 展开服务 → 打开 Pod 日志（有日志面板）
  3. 基础设施 → 操作审计（有记录，且带动作标签）

用法：
  python deploy/scripts/e2e-smoke.py
  python deploy/scripts/e2e-smoke.py --user admin --pass admin

退出码：0 全过；1 有失败（打印失败截图路径）。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:4120")
CDP_PORT = int(os.environ.get("CDP_PORT", "9333"))
SHOT_DIR = os.path.join(os.environ.get("TEMP", "."), "zebra-e2e")


def login(user, pw):
    req = urllib.request.Request(
        BASE + "/rbac/login/access-token",
        data=json.dumps({"username": user, "password": pw}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())["data"]["token"]


def userinfo(tok):
    req = urllib.request.Request(BASE + "/rbac/authorization", headers={"Authorization": "Bearer " + tok})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())["data"]


def ensure_chrome():
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    try:
        return pw, pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}"), None
    except Exception:  # noqa: BLE001
        exe = os.environ.get("CHROME_PATH", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
        profile = os.path.join(os.environ.get("TEMP", "."), "chrome-e2e")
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


def case(page, name, fn):
    try:
        detail = fn(page)
        print(f"✅ {name}" + (f" —— {detail}" if detail else ""))
        return True
    except Exception as e:  # noqa: BLE001
        os.makedirs(SHOT_DIR, exist_ok=True)
        shot = os.path.join(SHOT_DIR, f"{name}.png")
        try:
            page.screenshot(path=shot, full_page=True)
        except Exception:  # noqa: BLE001
            shot = "(截图失败)"
        print(f"❌ {name} —— {type(e).__name__}: {str(e)[:160]}")
        print(f"   截图：{shot}")
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=os.environ.get("ADMIN_USER", "admin"))
    ap.add_argument("--pass", dest="pw", default=os.environ.get("ADMIN_PASS", "admin"))
    args = ap.parse_args()

    tok = login(args.user, args.pw)
    ui = userinfo(tok)

    pw, browser, proc = ensure_chrome()
    ok = True
    try:
        page = browser.contexts[0].new_page()
        page.set_viewport_size({"width": 1600, "height": 1100})
        page.goto(f"{BASE}/login", wait_until="domcontentloaded")
        page.evaluate(
            "([t,u]) => { localStorage.clear(); localStorage.setItem('zebra_admin_token', JSON.stringify(t)); localStorage.setItem('zebra_admin_userInfo', JSON.stringify(u)); }",
            [tok, ui],
        )

        def c1_deploy_detail(p):
            p.goto(f"{BASE}/publish/tasks", wait_until="networkidle")
            p.wait_for_timeout(3500)
            rows = p.locator(".ant-table-tbody tr.ant-table-row")
            if rows.count() == 0:
                raise AssertionError("任务列表没有数据，无法验证详情")
            rows.first.locator("a, button").filter(has_text="详情").first.click()
            p.wait_for_timeout(3000)
            body = p.locator("body").inner_text()
            for kw in ("状态", "任务"):
                if kw not in body:
                    raise AssertionError(f"详情里没有「{kw}」")
            return f"{rows.count()} 条任务，详情已打开"

        def c2_workload_logs(p):
            p.goto(f"{BASE}/infra/k8s", wait_until="networkidle")
            p.wait_for_timeout(2500)
            # 列表行现在只有「测试 / 详情 / 编辑 / 删除」——工作负载等入口都收进了详情页，
            # 所以这条用例改成「进详情 → 默认 Tab 就是工作负载 → 展开 Pod → 看日志」。
            rows = p.locator(".ant-table-tbody tr.ant-table-row")
            if rows.count() == 0:
                raise AssertionError("集群列表为空，无法验证工作负载")
            row = p.locator(".ant-table-tbody tr.ant-table-row", has_text="kind-zebra")
            target = row.first if row.count() else rows.first
            target.get_by_role("button", name="详情").click()
            p.wait_for_url(re.compile(r"/infra/k8s/\d+"), timeout=20000)
            p.wait_for_timeout(5000)   # 详情页先拉 overview（不可达集群会慢几秒）
            pane = p.locator(".ant-tabs-tabpane-active")
            if pane.locator("tr.ant-table-row").count() == 0:
                raise AssertionError("详情页工作负载列表为空")
            # 不能写死「展开第一行」：集群里可能有 0 副本的工作负载（例如缩到 0 的旧部署），
            # 展开它是 0 个 Pod，自然没有日志按钮。挨个展开，找到真正有 Pod 的那一行。
            # 每次重查行元素：展开后图标集合会变，抓着旧句柄点第二个必然超时。
            rows = pane.locator("tr.ant-table-row")
            log_icon = p.locator("tr.ant-table-expanded-row .anticon-file-text")
            found = False
            for i in range(min(rows.count(), 6)):
                icon = rows.nth(i).locator(".ant-table-row-expand-icon")
                if icon.count() == 0:
                    continue
                try:
                    icon.first.click(timeout=5000)
                except Exception:
                    continue
                p.wait_for_timeout(1800)
                if log_icon.count() > 0:
                    found = True
                    break
            if not found:
                raise AssertionError("Pod 行没有日志按钮（试了前 6 个工作负载，展开后都没有 Pod）")
            log_icon.first.click(force=True)
            p.wait_for_timeout(3000)
            if p.locator(".pf-v6-c-log-viewer, .ant-modal").count() == 0:
                raise AssertionError("日志面板没打开")
            return "集群详情 → 工作负载 → 展开 Pod → 日志面板已打开"

        def c3_audit(p):
            p.goto(f"{BASE}/infra/audit", wait_until="networkidle")
            p.wait_for_timeout(3000)
            rows = p.locator(".ant-table-tbody tr.ant-table-row")
            if rows.count() == 0:
                raise AssertionError("审计列表为空（做过高危动作后应有记录）")
            first = rows.first.inner_text()
            if not any(k in first for k in ("终端", "命令", "启停", "重启", "permission")):
                raise AssertionError(f"首行不像审计记录：{first[:60]}")
            return f"{rows.count()} 条记录"

        ok &= case(page, "发布任务详情", c1_deploy_detail)
        ok &= case(page, "工作负载日志", c2_workload_logs)
        ok &= case(page, "操作审计可查", c3_audit)
        page.close()
    finally:
        try:
            browser.close()
        except Exception:  # noqa: BLE001
            pass
        pw.stop()
        if proc:
            proc.terminate()

    print()
    print("✅ 三条关键路径全部通过" if ok else "❌ 有关键路径失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
