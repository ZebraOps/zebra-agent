#!/usr/bin/env python3
"""全站页面体检：把「数值显示坏了」这类问题变成断言。

存在理由：每日自检原来只断言「元素存在、文案含关键词」，所以
`应用数 NaN 个`、`表格右边被裁掉又没滚动条` 这种问题一路跑到线上，
靠人眼看出来才报。这个脚本补上两类可自动判定的检查：

  1. 页面文本里不能出现 NaN / [object Object] / undefined 个 / undefined%
  2. 表格内容宽度超过容器时，容器必须能横向滚动（overflow-x: auto/scroll）
     宽度差 <16px 视为边框/滚动条取整，不算问题（实测 /infra/vendor 差 8px 属此类）

用法：
  python deploy/scripts/page-audit.py
  python deploy/scripts/page-audit.py --routes /publish/projects /infra/k8s

退出码：0 全过；1 有问题（打印路由 + 具体现象）。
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
CDP_PORT = int(os.environ.get("CDP_PORT", "9335"))

# 覆盖每个一级菜单的代表页 + 两个详情页（详情页最容易漏测，页签/数值问题都在这里出过）
ROUTES = [
    "/home",
    "/publish/tasks",
    "/publish/projects",
    "/publish/projects/2",
    "/publish/templates/build",
    "/publish/templates/deployment",
    "/publish/templates/params/build",
    "/publish/templates/params/deployment",
    "/publish/config/env",
    "/infra/k8s",
    "/infra/k8s/1",
    "/infra/linux",
    "/infra/linux/1",
    "/infra/git",
    "/infra/registry",
    "/infra/vendor",
    "/infra/language",
    "/infra/audit",
    "/org/users",
    "/permission/roles",
]

BAD_PATTERNS = [
    (re.compile(r"\bNaN\b"), "出现 NaN"),
    (re.compile(r"\[object Object\]"), "出现 [object Object]"),
    (re.compile(r"undefined\s*个"), "出现「undefined 个」"),
    (re.compile(r"undefined%"), "出现「undefined%」"),
]

PROBE = r"""
(() => {
  const out = { tables: [], text: document.body.innerText || '' };
  document.querySelectorAll('.ant-table-content, .ant-table-body').forEach((t) => {
    const sw = t.scrollWidth, cw = t.clientWidth;
    out.tables.push({
      scrollW: sw, clientW: cw,
      overflowX: getComputedStyle(t).overflowX,
      needScroll: sw > cw + 16,   // <16px 是边框/滚动条取整，肉眼看不出来
    });
  });
  return JSON.stringify(out);
})()
"""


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
        profile = os.path.join(os.environ.get("TEMP", "."), "chrome-page-audit")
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=os.environ.get("ADMIN_USER", "admin"))
    ap.add_argument("--pass", dest="pw", default=os.environ.get("ADMIN_PASS", "admin"))
    ap.add_argument("--routes", nargs="*", default=ROUTES)
    ap.add_argument("--wait", type=int, default=6000, help="每个页面等多久（毫秒）")
    args = ap.parse_args()

    tok = login(args.user, args.pw)
    ui = userinfo(tok)

    pw, browser, proc = ensure_chrome()
    problems = []
    try:
        page = browser.contexts[0].new_page()
        page.set_viewport_size({"width": 1600, "height": 1100})
        page.goto(f"{BASE}/login", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        page.evaluate(
            "([t,u]) => { localStorage.clear();"
            "localStorage.setItem('zebra_admin_token', JSON.stringify(t));"
            "localStorage.setItem('zebra_admin_userInfo', JSON.stringify(u)); }",
            [tok, ui],
        )

        for route in args.routes:
            # 别用 networkidle：首页有轮询/长连接，永远等不到「网络空闲」
            page.goto(BASE + route, wait_until="domcontentloaded", timeout=20000)
            page.wait_for_timeout(args.wait)
            raw = page.evaluate(PROBE)
            d = json.loads(raw)
            text = d.get("text") or ""
            hits = [msg for pat, msg in BAD_PATTERNS if pat.search(text)]
            scroll_issues = [
                t for t in d.get("tables", [])
                if t["needScroll"] and t["overflowX"] not in ("auto", "scroll")
            ]
            if hits or scroll_issues:
                detail = []
                if hits:
                    detail.append("文本：" + "、".join(hits))
                for t in scroll_issues[:3]:
                    detail.append(f"表格 {t['scrollW']}>{t['clientW']} 但 overflow-x={t['overflowX']}")
                problems.append((route, detail))
                print(f"❌ {route} —— {'；'.join(detail)}")
            else:
                print(f"✅ {route}")
        page.close()
    finally:
        try:
            browser.close()
        except Exception:  # noqa: BLE001
            pass
        if proc:
            proc.terminate()
        pw.stop()

    if problems:
        print(f"\n❌ 页面体检有 {len(problems)} 个页面不合格（{len(args.routes)} 个路由）")
        return 1
    print(f"\n✅ 页面体检全过（{len(args.routes)} 个路由：无 NaN/对象泄漏，表格超出时可横向滚动）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
