"""对真实 HTTP 的冒烟：起一个本地 OpenAI 兼容桩（/v1/chat/completions），
验证 ModelGateway 只靠 base_url + model + key 就能换 provider（不是 monkeypatch SDK）。

为什么不用真模型：本机没有 ollama，腾讯 lkeap 的月度额度已用尽（429 quota exceeded）。
这条测试保证「协议层是对的」，真机冒烟留作待办。
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from assistant.modelgw import ModelConfig, ModelGateway


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):                                   # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        model = body.get("model", "")
        payload = {
            "id": "stub-1",
            "object": "chat.completion",
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": f"我是 {model}"},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        }
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):                        # 静音
        pass


@pytest.fixture()
def stub_server():
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def test_two_providers_same_gateway(stub_server):
    rec = []
    a = ModelGateway(ModelConfig("prov-a", "model-a", stub_server, "k1", 0.001, 0.002, 64), recorder=rec.append)
    b = ModelGateway(ModelConfig("prov-b", "model-b", stub_server, "k2", 0, 0, 64), recorder=rec.append)
    ra, rb = a.chat([{"role": "user", "content": "hi"}]), b.chat([{"role": "user", "content": "hi"}])
    assert ra.content == "我是 model-a"
    assert rb.content == "我是 model-b"
    assert ra.prompt_tokens == 11 and ra.completion_tokens == 7
    assert round(ra.cost, 6) == round((11 * 0.001 + 7 * 0.002) / 1000, 6)
    assert [r["provider"] for r in rec] == ["prov-a", "prov-b"]
    assert all(r["status"] == "ok" for r in rec)
