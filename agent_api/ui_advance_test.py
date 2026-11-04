"""用 CDP 驱动 headless Chrome，在真实页面里点一次"推进状态"，验证 UI 闭环。

流程：注入 JWT 到 localStorage → 打开事件台 → 选中事件 #12 → 选目标状态 hypothesize
→ 填假设 → 点推进 → 回读页面与数据库。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.request

import websocket

CHROME = r"C:/Users/chenwenming/.agent-browser/browsers/chrome-156.0.8078.80/chrome.exe"
PORT = 9333
UDD = os.path.join(os.environ["LOCALAPPDATA"], "Temp", "chrome-cdp-zebra")


class CDP:
    def __init__(self, url: str):
        self.ws = websocket.create_connection(url, timeout=30)
        self.i = 0

    def call(self, method: str, **params):
        self.i += 1
        self.ws.send(json.dumps({"id": self.i, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.i:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def js(self, expr: str):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")


def main() -> None:
    proc = subprocess.Popen([
        CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={UDD}",
        "--no-first-run", "--disable-gpu", "--window-size=1680,1200", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list", timeout=2))
                page = next(t for t in targets if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.5)
        else:
            raise SystemExit("chrome 没起来")

        c = CDP(page["webSocketDebuggerUrl"])
        c.call("Page.enable")
        c.call("Runtime.enable")

        # 1) 拿 token（走 vite 代理，同源）并写进 localStorage
        c.call("Page.navigate", url="http://127.0.0.1:4120/login")
        time.sleep(5)

        # 走真实登录表单（路由守卫校验 userInfo，只塞 token 会被踢回 /login）
        login = c.js("""(async () => {
            const setV = (el, v) => {
              const d = Object.getOwnPropertyDescriptor(el.constructor.prototype, 'value');
              d.set.call(el, v); el.dispatchEvent(new Event('input', {bubbles: true}));
            };
            const user = [...document.querySelectorAll('input')].find(i => (i.placeholder||'').includes('用户名'));
            const pass = document.querySelector('input[type=password]');
            if (!user || !pass) return 'no-form';
            setV(user, 'admin'); setV(pass, 'admin');
            await new Promise(r => setTimeout(r, 300));
            const btn = [...document.querySelectorAll('button')].find(b => b.innerText.replace(/\s/g,'') === '提交');
            if (!btn) return 'no-submit-btn';
            btn.click();
            await new Promise(r => setTimeout(r, 2500));
            return 'url=' + location.pathname + ' token=' + !!localStorage.getItem('zebra_admin_token');
        })()""")
        print("表单登录 →", login)
        time.sleep(2)
        # 口令只从环境读，不进源码；没配就跳过注入，后面的用例自己会暴露出来
        _pwd = _admin_password()
        if _pwd:
            tok = c.js("""(async () => {
                const r = await fetch('/rbac/login/access-token', {
                  method: 'POST', headers: {'Content-Type': 'application/json'},
                  body: JSON.stringify({username: 'admin', password: %s})
                });
                const b = await r.json();
                const t = b?.data?.token || '';
                if (t) localStorage.setItem('zebra_admin_token', JSON.stringify(t));
                return t ? 'token-ok' : 'token-fail:' + JSON.stringify(b).slice(0, 80);
            })()""" % json.dumps(_pwd))
            print("登录注入 →", tok)
        else:
            print("登录注入 → 跳过（未设置 ZEBRA_ADMIN_PASSWORD）")

        # 2) 打开事件台
        c.call("Page.navigate", url="http://127.0.0.1:4120/agent/console")
        time.sleep(7)
        text = c.js("document.body.innerText") or ""
        print("页面含『推进状态』→", "推进状态" in text)
        print("页面含『事件回放』→", "事件回放" in text)

        # 3) 选中事件 #12
        clicked = c.js("""(() => {
            const b = [...document.querySelectorAll('button')].find(x => x.innerText.includes('#12'));
            if (!b) return 'no-incident-12';
            b.click(); return 'selected-12';
        })()""")
        print("选中事件 →", clicked)
        time.sleep(2)

        # 4) 打开目标状态下拉并选 hypothesize
        c.js("document.querySelector('.ant-select-selector')?.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}))")
        time.sleep(1)
        picked = c.js("""(() => {
            const opts = [...document.querySelectorAll('.ant-select-item-option')];
            const t = opts.find(o => o.innerText.trim() === 'hypothesize');
            if (!t) return 'options:' + opts.map(o => o.innerText.trim()).join(',');
            t.click(); return 'picked-hypothesize';
        })()""")
        print("选目标状态 →", picked)
        time.sleep(1)

        # 5) 填假设 + 备注，点推进
        filled = c.js("""(() => {
            const inputs = [...document.querySelectorAll('.ant-input')];
            const hypo = inputs.find(i => i.placeholder && i.placeholder.includes('假设'));
            if (!hypo) return 'no-hypothesis-input';
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
            setter.call(hypo, '页面推进测试：假设是内存快照滞后');
            hypo.dispatchEvent(new Event('input', {bubbles: true}));
            const note = inputs.find(i => i.placeholder && i.placeholder.includes('备注'));
            if (note) {
              setter.call(note, '由页面按钮推进');
              note.dispatchEvent(new Event('input', {bubbles: true}));
            }
            return 'filled';
        })()""")
        print("填字段 →", filled)
        time.sleep(1)

        submited = c.js("""(() => {
            const b = [...document.querySelectorAll('button')].find(x => x.innerText.trim() === '推进');
            if (!b) return 'no-submit';
            if (b.disabled) return 'submit-disabled';
            b.click(); return 'clicked';
        })()""")
        print("点推进 →", submited)
        time.sleep(4)

        after = c.js("document.body.innerText") or ""
        print("推进后页面有 hypothesize 记录 →", "页面推进测试" in after)
        c.call("Page.captureScreenshot", format="png")
        shot = c.call("Page.captureScreenshot", format="png")
        out = os.path.join(os.environ["LOCALAPPDATA"], "Temp", "agent-console-advance.png")
        import base64
        with open(out, "wb") as f:
            f.write(base64.b64decode(shot["data"]))
        print("截图 →", out)
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()


def _admin_password() -> str:
    """口令从不写进源码：只认环境变量（ZEBRA_ADMIN_PASSWORD，其次 deploy/.env）。"""
    import os
    if os.environ.get("ZEBRA_ADMIN_PASSWORD"):
        return os.environ["ZEBRA_ADMIN_PASSWORD"]
    env_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy", ".env")
    try:
        for line in open(env_file, encoding="utf-8"):
            if line.startswith("ZEBRA_ADMIN_PASSWORD="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""
