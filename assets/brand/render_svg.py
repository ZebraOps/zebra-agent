"""把 SVG 候选渲染成多尺寸 PNG（Chrome 渲染，不用 cairosvg）。

  python render_svg.py A1 B1 C1
产物：assets/brand/render/<label>_512.png / _128.png / _48.png / _32.png
"""
import base64
import json
import pathlib
import subprocess
import sys
import time
import urllib.request

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9333
ROOT = pathlib.Path(__file__).resolve().parent
SVG = ROOT / "svg"
OUT = ROOT / "render"


class CDP:
    def __init__(self, ws_url):
        import websocket
        self.ws = websocket.create_connection(ws_url, timeout=60)
        self.i = 0

    def call(self, method, **params):
        self.i += 1
        self.ws.send(json.dumps({"id": self.i, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.i:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})


def main(labels):
    OUT.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [CHROME, "--headless=new", f"--remote-debugging-port={PORT}",
         f"--user-data-dir={ROOT / 'profile'}", "--no-first-run", "--disable-gpu",
         "--hide-scrollbars", "--window-size=700,700", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        page = None
        for _ in range(40):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list"))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.5)
        c = CDP(page["webSocketDebuggerUrl"])
        c.call("Page.enable")
        for label in labels:
            svg = (SVG / f"{label}.svg").read_text(encoding="utf-8")
            for size in (512, 128, 48, 32):
                # 用 <img> 固定尺寸渲染，保证裁的是矢量而不是缩放位图
                html = ("<html><body style='margin:0;background:transparent'>"
                        f"<img src='data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}' "
                        f"width='{size}' height='{size}' style='display:block'>"
                        "</body></html>")
                url = "data:text/html;base64," + base64.b64encode(html.encode()).decode()
                c.call("Page.navigate", url=url)
                time.sleep(0.4)
                shot = c.call("Page.captureScreenshot", format="png",
                              clip={"x": 0, "y": 0, "width": size, "height": size, "scale": 1})
                (OUT / f"{label}_{size}.png").write_bytes(base64.b64decode(shot["data"]))
            print(f"[render] {label} ok")
    finally:
        proc.terminate()


if __name__ == "__main__":
    main(sys.argv[1:] or ["A1"])
