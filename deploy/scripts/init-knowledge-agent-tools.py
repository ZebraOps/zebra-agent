#!/usr/bin/env python3
"""把知识库相关的三个手工工具登记进「能力管理」（小马才会用）。

为什么是手工登记、而不是等 catalog 自动生成：
`tools/gen_catalog.py` 只读 CICD / RBAC 的契约快照，RAG 的 `/api/query` 不是资源式 CRUD，
自动生成会得到一个形态别扭的工具。所以知识库这层手写三行登记，形状与 catalog 一致
（一个工具 + 一个 call 动作），执行仍走 registry 的通用实现：
读操作直接调，写操作强制 dry_run → 人工审批 → 执行。

幂等：已存在同名工具就跳过，重跑应输出「新建 0」。

用法：python deploy/scripts/init-knowledge-agent-tools.py
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

ASSISTANT = "http://127.0.0.1:4126"
GATEWAY = "http://127.0.0.1:4120"

TOOLS = [
    {
        "name": "rag_query",
        "service": "rag",
        "method": "POST",
        "path": "/rag/query",
        "risk": "read",
        "perm": "rag:query:create",
        "title_zh": "知识库问答",
        "descr_zh": ("查平台知识库（SOP/故障复盘/规范文档），问题进、答案 + 出处出。"
                     "回答「平台怎么用 / 这类故障怎么处理」前先调它，不要凭记忆答。"
                     "body: {question, collection_ids?, top_k?}"),
    },
    {
        "name": "rag_documents",
        "service": "rag",
        "method": "GET",
        "path": "/rag/documents",
        "risk": "read",
        "perm": "rag:documents:list",
        "title_zh": "知识库文档",
        "descr_zh": ("列/搜知识库文档。query 支持 q（标题或正文关键字）、doc_type"
                     "（sop/incident/guide/best_practice）、status、collection_id、page、size。"
                     "用来看「库里到底写了什么」或找某篇文档的 doc_id。"),
    },
    {
        "name": "rag_document_create",
        "service": "rag",
        "method": "POST",
        "path": "/rag/documents",
        "risk": "write",
        "perm": "rag:documents:create",
        "title_zh": "知识库新建文档",
        "descr_zh": ("把结论沉淀进知识库（例如把一次故障整理成 SOP）。"
                     "body: {title, content, doc_type, collection_id?, status?, severity?, tags?}。"
                     "写操作必须人工审批：先 dry_run=true 预览，再带 approval_id 执行；"
                     "注意新建文档不会自动切片，入库后仍需在「文档管理」点发布。"),
    },
]


def http(method: str, url: str, body=None, token: str | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def main() -> int:
    token = http("POST", f"{GATEWAY}/rbac/login/access-token",
                 {"username": "admin", "password": "admin"})["data"]["token"]

    try:
        existing = {t["name"] for t in (http("GET", f"{ASSISTANT}/assistant/capabilities/tools",
                                             token=token).get("items") or [])}
    except (urllib.error.URLError, urllib.error.HTTPError) as exc:
        print(f"取不到能力清单（小马服务 4126 没起？）：{exc}")
        return 1

    created = 0
    for tool in TOOLS:
        if tool["name"] in existing:
            print(f"· {tool['name']} 已存在，跳过")
            continue
        try:
            http("POST", f"{ASSISTANT}/assistant/capabilities/tools", tool, token)
            created += 1
            print(f"+ {tool['name']}（{tool['risk']}）")
        except (urllib.error.URLError, urllib.error.HTTPError) as exc:
            print(f"! {tool['name']} 登记失败：{exc}")

    total = len(http("GET", f"{ASSISTANT}/assistant/capabilities/tools", token=token).get("items") or [])
    print(f"完成：新建 {created} 个；能力管理现有 {total} 个工具")
    return 0


if __name__ == "__main__":
    sys.exit(main())
