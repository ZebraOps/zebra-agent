"""本地 OpenAI 兼容桩：用于在没有可用模型额度时验证整条链路。

它不做推理，只按剧本走：
- 上下文里还没有 tool 结果 → 返回一个 cicd_k8s.get_pods 的 tool_call
- 已有 tool 结果 → 把该结果原文摘出来作为最终答案

这样「UI → assistant API → loop → 工具 → 网关 → kind」这条链是真的，只有模型是假的。
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):                                   # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        messages = body.get("messages") or []
        tool_msgs = [m for m in messages if m.get("role") == "tool"]

        if not tool_msgs:
            msg = {"role": "assistant", "content": "",
                   "tool_calls": [{"id": "call_stub_1", "type": "function",
                                   "function": {"name": "cicd_k8s",
                                                "arguments": json.dumps({"action": "get_pods",
                                                                         "params": {"id": 1},
                                                                         "query": {"namespace": "kube-system"}})}}]}
        else:
            raw = tool_msgs[-1].get("content") or ""
            try:
                data = json.loads(raw)
                pods = ((data.get("body") or {}).get("data") or [])
                names = [p.get("name") for p in pods][:8]
                text = f"kube-system 下有 {len(pods)} 个 pod：" + "、".join(names)
            except Exception:                            # noqa: BLE001
                text = f"工具返回：{raw[:200]}"
            msg = {"role": "assistant", "content": text}

        payload = {"id": "stub", "object": "chat.completion", "model": body.get("model", "stub"),
                   "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70}}
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 4199), Handler)
    print("stub model on http://127.0.0.1:4199/v1")
    server.serve_forever()
