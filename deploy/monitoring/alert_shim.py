#!/usr/bin/env python3
"""Alertmanager v2 API → ZebraAlert 接入的转接层。

为什么需要这一层：vmalert 只会按 Alertmanager 协议往 `<notifier.url>/api/v2/alerts`
POST 一个 JSON **数组**；而 ZebraAlert 的 alertmanager 归一化器吃的是
`{"alerts": [...]}` 包装。改任何一边都动到了主链路，所以中间放一个 30 行的转接：
  数组 → {"alerts": [...], "status": ...} → POST /alert/api/ingest/alertmanager

顺带做两件小事：
  - 去掉 vmalert 的 `alertname` 之外的噪声标签（不删，只透传，ZebraAlert 侧用得到）
  - 失败时打印响应体，方便在 docker logs 里查（不要静默丢告警）
"""
import json
import os
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

TARGET = os.environ.get(
    "ALERT_TARGET", "http://host.docker.internal:4127/alert/api/ingest/alertmanager?source=vmalert"
)
TOKEN = os.environ.get("ALERT_INGEST_TOKEN", "").strip()
PORT = int(os.environ.get("PORT", "9094"))


def _resolve_status(a: dict) -> str:
    """Alertmanager v2 的 alert 没有 status 字段：用 endsAt 判断。

    vmalert 对 firing 的告警发 endsAt="0001-01-01T00:00:00Z"（约定俗成的空值），
    恢复时发真实的过期时间。把「有真实 endsAt 且已过期」翻成 resolved，
    否则恢复信号永远到不了 ZebraAlert，告警一直挂着。
    """
    if str(a.get("status", "")).lower() in ("resolved", "firing"):
        return a["status"].lower()
    ends = str(a.get("endsAt") or "")
    if ends.startswith("0001-") or not ends:
        return "firing"
    try:
        from datetime import datetime, timezone
        dt = datetime.fromisoformat(ends.replace("Z", "+00:00"))
        return "resolved" if dt < datetime.now(timezone.utc) else "firing"
    except Exception:  # noqa: BLE001
        return "firing"


def forward(alerts):
    for a in alerts:
        a["status"] = _resolve_status(a)
    body = json.dumps({"alerts": alerts, "status": "firing"}).encode()
    req = urllib.request.Request(TARGET, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    if TOKEN:
        req.add_header("X-Alert-Token", TOKEN)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status, resp.read()[:300].decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        try:
            payload = json.loads(raw or b"[]")
        except Exception:  # noqa: BLE001
            self.send_response(400)
            self.end_headers()
            return
        alerts = payload if isinstance(payload, list) else payload.get("alerts", [])
        status, detail = forward(alerts)
        print(f"[shim] {len(alerts)} alert(s) → {status} {detail[:120]}", flush=True)
        self.send_response(202 if status else 502)
        self.end_headers()
        self.wfile.write(b"ok" if status else b"upstream error")

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
