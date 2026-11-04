"""本地 OpenAI 兼容桩：用于在没有可用模型额度时验证整条链路。

它不做推理，只按剧本走：
- 请求里带 tools（小马的 agent loop）→ 没有 tool 结果时吐一个 cicd_k8s.get_pods 的 tool_call；
  有 tool 结果时把结果原文摘出来当最终答案
- 请求里不带 tools（RAG 这种纯文本问答）→ 把用户消息里的上下文摘一段当答案
- /v1/embeddings → 确定性的「字面重合度」向量（1536 维、L2 归一化）

这样「UI → assistant API → loop → 工具 → 网关 → kind」和「文档 → 分块 → 向量 → 检索」
两条链都是真的，只有模型是假的。

注意：stub 的 embedding 是词袋哈希，只能表达字面重合，不是语义相似度。
它够用来验证链路通不通、分块和召回有没有跑，不能用来评估检索质量。
"""
from __future__ import annotations

import json
import math
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EMBED_DIM = 1536


def _tokens(text: str) -> list[str]:
    """中英混排的粗分词：CJK 取字二元组，拉丁取小写单词。"""
    text = (text or "").lower()
    words = re.findall(r"[a-z0-9_]+", text)
    cjk = re.findall(r"[\u4e00-\u9fff]", text)
    bigrams = ["".join(pair) for pair in zip(cjk, cjk[1:])] if len(cjk) > 1 else cjk
    return words + bigrams


def embed(text: str) -> list[float]:
    """确定性词袋向量：同一个字符串在任何进程里都得到同一个向量。"""
    vec = [0.0] * EMBED_DIM
    for tok in _tokens(text):
        # 自带 FNV-1a，不能依赖 Python 的 hash()——它每个进程都加盐
        h = 2166136261
        for ch in tok:
            h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
        vec[h % EMBED_DIM] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


class Handler(BaseHTTPRequestHandler):
    def _send(self, payload: dict) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):                                   # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")

        # 向量接口：RAG 的分块嵌入走这里
        if self.path.rstrip("/").endswith("/embeddings"):
            inputs = body.get("input")
            if isinstance(inputs, str):
                inputs = [inputs]
            data = [{"object": "embedding", "index": i, "embedding": embed(text)}
                    for i, text in enumerate(inputs or [])]
            self._send({"object": "list", "model": body.get("model", "stub"),
                        "data": data, "usage": {"prompt_tokens": 10, "total_tokens": 10}})
            return

        messages = body.get("messages") or []
        tool_msgs = [m for m in messages if m.get("role") == "tool"]

        if body.get("tools") and not tool_msgs:
            msg = {"role": "assistant", "content": "",
                   "tool_calls": [{"id": "call_stub_1", "type": "function",
                                   "function": {"name": "cicd_k8s",
                                                "arguments": json.dumps({"action": "get_pods",
                                                                         "params": {"id": 1},
                                                                         "query": {"namespace": "kube-system"}})}}]}
        elif tool_msgs:
            raw = tool_msgs[-1].get("content") or ""
            try:
                data = json.loads(raw)
                pods = ((data.get("body") or {}).get("data") or [])
                names = [p.get("name") for p in pods][:8]
                text = f"kube-system 下有 {len(pods)} 个 pod：" + "、".join(names)
            except Exception:                            # noqa: BLE001
                text = f"工具返回：{raw[:200]}"
            msg = {"role": "assistant", "content": text}
        else:
            # 纯文本请求（RAG 问答）：把最后一条用户消息里的上下文摘出来当答案
            user = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
            excerpt = (user or "").strip().replace("\n", " ")
            msg = {"role": "assistant",
                   "content": f"（stub 模型）根据检索到的资料：{excerpt[:260]}"}

        self._send({"id": "stub", "object": "chat.completion", "model": body.get("model", "stub"),
                    "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70}})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 4199), Handler)
    print("stub model on http://127.0.0.1:4199/v1")
    server.serve_forever()
