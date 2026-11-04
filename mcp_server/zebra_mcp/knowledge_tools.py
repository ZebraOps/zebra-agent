"""知识库工具（RAG）——让 agent 能查平台的 SOP / 故障复盘，而不是靠模型记忆瞎答。

为什么单独一个模块、而不是走 registry 的目录生成：
catalog 是从各服务的 OpenAPI 自动抽的，RAG 的 `/api/query` 不是资源式 CRUD
（没有 list/get/create 这些 action），塞进目录只会生成一个形态别扭的工具。
这里手写一个语义清晰的 rag_query：问题进、答案 + 出处出。

鉴权与业务工具一致：走网关 /rag/query，带当前用户 JWT，受 RBAC 约束。
"""
from __future__ import annotations

import json
import os
from typing import Any

import httpx

GATEWAY = os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121")


def register_knowledge_tools(mcp, token_provider, gateway: str = GATEWAY) -> int:
    """把知识库工具注册到 MCP server，返回注册数量。"""
    base = gateway.rstrip("/")

    @mcp.tool(
        name="rag_query",
        description=(
            "查平台知识库（SOP、故障复盘、规范文档），返回答案和出处。"
            "回答“平台怎么用/某类故障怎么处理”这类问题前优先调它，不要凭记忆答。"
            "collection_ids 留空表示全库检索；top_k 默认 5，最大 20。"
        ),
    )
    def rag_query(question: str, collection_ids: list[int] | None = None, top_k: int = 5) -> dict:
        payload: dict[str, Any] = {"question": question, "top_k": top_k}
        if collection_ids:
            payload["collection_ids"] = collection_ids
        try:
            with httpx.Client(timeout=90) as http:
                r = http.post(
                    f"{base}/rag/query",
                    headers={"Authorization": f"Bearer {token_provider()}",
                             "Content-Type": "application/json"},
                    content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                )
        except Exception as exc:                        # noqa: BLE001
            return {"ok": False, "error": f"网关不可达: {exc}"}

        if r.status_code != 200:
            return {"ok": False, "http_status": r.status_code, "body": r.text[:400]}

        try:
            body = r.json()
        except Exception:                               # noqa: BLE001
            return {"ok": False, "error": "返回不是 JSON", "body": r.text[:400]}

        data = (body or {}).get("data") or {}
        sources = data.get("sources") or []
        # 出处只留「能点回去」的字段，别把整段正文再塞一遍（模型上下文很贵）
        return {
            "ok": True,
            "answer": data.get("answer") or "",
            "sources": [
                {"doc_id": s.get("doc_id"), "title": s.get("title"),
                 "collection_id": s.get("collection_id"), "chunk_index": s.get("chunk_index")}
                for s in sources
            ],
            "query_id": data.get("query_id"),
        }

    return 1
