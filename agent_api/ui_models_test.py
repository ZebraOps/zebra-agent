"""CDP：在模型配置页新增一个模型、点测试连接，验证整条产品路径。

用 ollama 风格的不存在 key 也能跑通「连通性探测」：这里打的是本地桩（4199）。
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
        CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={UDD}+models",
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
        print("登录 →", js(c, """
            const u = [...document.querySelectorAll('input')].find(i => (i.placeholder||'').includes('用户名'));
            const p = document.querySelector('input[type=password]');
            if (!u || !p) return 'no-form';
            setVal(u, 'admin'); setVal(p, 'admin');
            return new Promise(r => setTimeout(() => {
                const btn = [...document.querySelectorAll('button')].find(b => b.innerText.split(' ').join('') === '提交');
                if (btn) btn.click();
                setTimeout(() => r(location.pathname), 3000);
            }, 400));
        """))
        time.sleep(2)

        c.call("Page.navigate", url="http://127.0.0.1:4120/agent/models"); time.sleep(8)
        print("页面标题 →", c.js("document.body.innerText.includes('模型配置')"))
        print("已有模型行 →", c.js("document.querySelectorAll('.ant-table-tbody tr.ant-table-row').length"))

        print("点新增 →", c.js("""(() => {
            const b = [...document.querySelectorAll('button')].find(x => x.innerText.includes('新增模型'));
            if (!b) return 'no-button';
            b.click(); return 'clicked';
        })()"""))
        time.sleep(2)
        print("填表单 →", js(c, """
            const inputs = [...document.querySelectorAll('.ant-modal input')];
            const model = inputs.find(i => (i.placeholder||'').includes('deepseek-chat'));
            const base = inputs.find(i => (i.placeholder||'').includes('https://api.deepseek.com/v1'));
            if (!model || !base) return 'no-inputs:' + inputs.map(i=>i.placeholder).join(',');
            setVal(model, 'stub-ui-test');
            setVal(base, 'http://127.0.0.1:4199/v1');
            return 'filled';
        """))
        time.sleep(1)
        print("保存 →", c.js("""(() => {
            const b = [...document.querySelectorAll('.ant-modal button')].find(x => x.innerText.split(' ').join('') === '保存');
            if (!b) return 'no-save';
            b.click(); return 'clicked';
        })()"""))
        time.sleep(4)

        print("行数（新增后）→", c.js("document.querySelectorAll('.ant-table-tbody tr.ant-table-row').length"))
        print("点测试 →", c.js("""(() => {
            const rows = [...document.querySelectorAll('.ant-table-tbody tr.ant-table-row')];
            const target = rows.find(r => r.innerText.includes('stub-ui-test'));
            if (!target) return 'no-row';
            const b = [...target.querySelectorAll('button')].find(x => x.innerText.includes('测试'));
            if (!b) return 'no-test-btn';
            b.click(); return 'clicked';
        })()"""))
        time.sleep(6)
        print("测试结果列 →", c.js("""(() => {
            const rows = [...document.querySelectorAll('.ant-table-tbody tr.ant-table-row')];
            const target = rows.find(r => r.innerText.includes('stub-ui-test'));
            return target ? target.innerText.replace(/\\n/g, ' | ').slice(0, 200) : 'no-row';
        })()"""))

        shot = c.call("Page.captureScreenshot", format="png")
        out = os.path.join(os.environ["LOCALAPPDATA"], "Temp", "xiaoma-models.png")
        with open(out, "wb") as f:
            f.write(base64.b64decode(shot["data"]))
        print("截图 →", out)
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
