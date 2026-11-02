"""CDP 驱动 headless Chrome：点浮窗、提问、读回答。

验证的是「UI → /assistant/chat(SSE) → loop → 工具 → 网关 → kind」这条链；
模型此时是本地桩（tools/stub_model_server.py），工具与数据是真的。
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
from ui_advance_test import CDP, CHROME, PORT, UDD  # noqa: E402

SET_VALUE = """
function setVal(el, v) {
  const proto = el.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, v);
  el.dispatchEvent(new Event('input', { bubbles: true }));
}
"""


def js(c: CDP, body: str):
    return c.js("(() => {" + SET_VALUE + body + "})()")


def main() -> None:
    proc = subprocess.Popen([
        CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={UDD}+xm",
        "--no-first-run", "--disable-gpu", "--window-size=1680,1200", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list")) if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.5)
        c = CDP(page["webSocketDebuggerUrl"])
        c.call("Page.enable"); c.call("Runtime.enable")

        c.call("Page.navigate", url="http://127.0.0.1:4120/login")
        for _ in range(20):
            time.sleep(1)
            if c.js("document.querySelectorAll('input').length >= 2"):
                break
        print("登录页就绪 →", c.js("location.pathname"),
              "| inputs =", c.js("document.querySelectorAll('input').length"))

        print("登录 →", js(c, """
            const u = [...document.querySelectorAll('input')].find(i => (i.placeholder||'').includes('用户名'));
            const p = document.querySelector('input[type=password]');
            if (!u || !p) return 'no-form';
            setVal(u, 'admin'); setVal(p, 'admin');
            return new Promise(r => setTimeout(() => {
                const btn = [...document.querySelectorAll('button')].find(b => b.innerText.replace(/\s/g,'') === '提交');
                if (btn) btn.click();
                setTimeout(() => r(location.pathname), 3000);
            }, 400));
        """))
        time.sleep(2)

        c.call("Page.navigate", url="http://127.0.0.1:4120/home"); time.sleep(8)   # 换个页面，证明入口是全局的
        print("顶栏机器人按钮存在 →", c.js("!!document.querySelector('.anticon-robot')"))
        print("点开小马 →", c.js("""(() => {
            const icon = document.querySelector('.anticon-robot');
            if (!icon) return 'no-robot-icon';
            (icon.closest('button') || icon).click(); return 'clicked';
        })()"""))
        time.sleep(2)
        print("抽屉出现 →", c.js("!!document.querySelector('.ant-drawer-content')"))

        asked = js(c, """
            const ta = document.querySelector('.ant-drawer-content textarea');
            if (!ta) return 'no-textarea';
            setVal(ta, '现在 kube-system 里有哪些 pod？');
            return 'filled';
        """)
        print("填入问题 →", asked)
        time.sleep(1)
        print("点发送 →", c.js("""(() => {
            const btns = [...document.querySelectorAll('.ant-drawer-content button')];
            const send = btns.find(b => b.querySelector('.anticon-send'));
            if (!send) return 'no-send';
            send.click(); return 'clicked';
        })()"""))

        text = ""
        for _ in range(20):
            time.sleep(2)
            text = c.js("document.querySelector('.ant-drawer-content')?.innerText || ''") or ""
            if "coredns" in text:
                break
        print("抽屉文本：", text.replace("\n", " | ")[:400])
        print("含真实 pod 名 →", "coredns" in text)

        shot = c.call("Page.captureScreenshot", format="png")
        out = os.path.join(os.environ["LOCALAPPDATA"], "Temp", "xiaoma-drawer.png")
        with open(out, "wb") as f:
            f.write(base64.b64decode(shot["data"]))
        print("截图 →", out)
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
