"""在页面里把一条 incident 从 hypothesize 一路推到 closed（全程点按钮，不碰 CLI）。

依赖：控制面 API(4125)、vite dev(4120)、库里已有待审批单 #13。
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
from ui_advance_test import CDP, CHROME, PORT, UDD, main as _unused  # noqa: F401


SET_VALUE = """
function setVal(el, v) {
  const proto = el.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, v);
  el.dispatchEvent(new Event('input', { bubbles: true }));
}
"""


def js(c: CDP, body: str):
    return c.js("(() => {" + SET_VALUE + body + "})()")


def pick_target(c: CDP, target: str) -> str:
    c.js("document.querySelector('.ant-select-selector')?.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}))")
    time.sleep(0.8)
    return c.js(f"""(() => {{
        const o = [...document.querySelectorAll('.ant-select-item-option')].find(x => x.innerText.trim() === '{target}');
        if (!o) return 'no-option:' + [...document.querySelectorAll('.ant-select-item-option')].map(x=>x.innerText.trim()).join(',');
        o.click(); return 'ok';
    }})()""")


def fill(c: CDP, placeholder_kw: str, value: str, tag: str = "input") -> str:
    return js(c, f"""
        const nodes = [...document.querySelectorAll('{tag}')];
        const el = nodes.find(n => (n.placeholder || '').includes('{placeholder_kw}'));
        if (!el) return 'no-{placeholder_kw}';
        setVal(el, {json.dumps(value, ensure_ascii=False)});
        return 'ok';
    """)


def click_advance(c: CDP) -> str:
    return c.js("""(() => {
        const b = [...document.querySelectorAll('button')].find(x => x.innerText.trim() === '推进');
        if (!b) return 'no-button';
        if (b.disabled) return 'disabled';
        b.click(); return 'clicked';
    })()""")


def state(c: CDP) -> str:
    return c.js("""(() => {
        const t = document.body.innerText;
        const m = t.match(/当前 (\\w+)，可去往/);
        return m ? m[1] : 'unknown';
    })()""")


def main() -> None:
    proc = subprocess.Popen([
        CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={UDD}+loop",
        "--no-first-run", "--disable-gpu", "--window-size=1680,1400", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list")) if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.5)
        else:
            raise SystemExit("chrome 没起来")

        c = CDP(page["webSocketDebuggerUrl"])
        c.call("Page.enable")
        c.call("Runtime.enable")

        # 登录
        c.call("Page.navigate", url="http://127.0.0.1:4120/login")
        time.sleep(5)
        print("登录 →", js(c, """
            const u = [...document.querySelectorAll('input')].find(i => (i.placeholder||'').includes('用户名'));
            const p = document.querySelector('input[type=password]');
            setVal(u, 'admin'); setVal(p, 'admin');
            return new Promise(r => setTimeout(() => {
                [...document.querySelectorAll('button')].find(b => b.innerText.replace(/\\s/g,'') === '提交').click();
                setTimeout(() => r(location.pathname), 2500);
            }, 300));
        """))

        c.call("Page.navigate", url="http://127.0.0.1:4120/agent/console")
        time.sleep(8)
        print("选中 #12 →", c.js("[...document.querySelectorAll('button')].find(x => x.innerText.includes('#12'))?.click() || 'clicked'"))
        time.sleep(2)

        cur = state(c)
        print("起始状态:", cur)

        def step(target: str, fills: list[tuple[str, str, str]]) -> None:
            nonlocal cur
            if cur == target:
                return
            got = pick_target(c, target)
            print(f"目标 {target} →", got)
            if not got.startswith("ok"):
                return
            for kw, val, tag in fills:
                print(f"  填[{kw}] →", fill(c, kw, val, tag=tag))
            print("  推进 →", click_advance(c))
            time.sleep(4)
            cur = state(c)
            print("  当前状态:", cur)

        step("plan", [("方案", "reload 网关配置" + chr(10) + "回查 /admin/routes 确认 200", "textarea")])
        step("awaiting_approval", [("审批单 ID", "13", "input")])
        step("acting", [("工具调用 ID", "33", "input")])
        step("verifying", [("验证结果", '{"before":"5xx 12%","after":"5xx 0%"}', "textarea")])
        step("closed", [("备注", "页面闭环完成", "input")])

        text = c.js("document.body.innerText") or ""
        print("最终状态:", state(c), "| 页面出现『closed』:", "closed" in text)

        shot = c.call("Page.captureScreenshot", format="png")
        out = os.path.join(os.environ["LOCALAPPDATA"], "Temp", "agent-console-closed.png")
        with open(out, "wb") as f:
            f.write(base64.b64decode(shot["data"]))
        print("截图 →", out)
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
