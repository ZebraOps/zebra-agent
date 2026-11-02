#!/usr/bin/env python3
"""从各服务的在线 API 文档里抽参数与请求体字段，生成 tools/schema_hints.yaml。

为什么需要：工具是「一个资源一个工具 + action 参数」，MCP 的 inputSchema 只能有一个
通用对象，模型并不知道某个 action 该带哪些字段。把每个 action 的字段名/必填项写进
工具描述，是当前最简单有效的补偿。

支持两种文档格式：OpenAPI 3（RBAC）与 Swagger 2（Gateway）。
CICD 的 /swagger/doc.json 当前返回 500（被测系统自身问题），会被记为 missing。

用法：
    python tools/enrich_schema.py            # 拉在线文档并写 schema_hints.yaml
    python tools/enrich_schema.py --check    # 只报告覆盖率，不写文件
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "tools" / "catalog.yaml"
HINTS = ROOT / "tools" / "schema_hints.yaml"

DOCS = {
    "rbac": os.environ.get("ZEBRA_DOC_RBAC", "http://127.0.0.1:4122/openapi.json"),
    "cicd": os.environ.get("ZEBRA_DOC_CICD", "http://127.0.0.1:4123/swagger/doc.json"),
    "gateway": os.environ.get("ZEBRA_DOC_GATEWAY", "http://127.0.0.1:4121/swagger/doc.json"),
}


def fetch(url: str) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.load(r)
    except Exception as exc:                       # noqa: BLE001
        print(f"[hints] 拉取失败 {url}: {exc}", file=sys.stderr)
        return None


def deref(doc: dict, node: dict | None, depth: int = 0) -> dict:
    """展开 $ref（只支持本地引用，够用）。"""
    if not node or depth > 5:
        return node or {}
    ref = node.get("$ref")
    if not ref or not ref.startswith("#/"):
        return node
    target: dict = doc
    for part in ref.lstrip("#/").split("/"):
        target = target.get(part, {}) if isinstance(target, dict) else {}
    return deref(doc, target, depth + 1)


def extract(doc: dict) -> dict[tuple[str, str], dict]:
    """→ {(METHOD, path): {body_fields, body_required, query, body_is_array}}"""
    out: dict[tuple[str, str], dict] = {}
    is_v3 = "openapi" in doc
    for path, ops in (doc.get("paths") or {}).items():
        for method, op in ops.items():
            if method.upper() not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                continue
            info = {"query": [], "body_fields": [], "body_required": [], "body_is_array": False}
            params = op.get("parameters") or []
            for p in params:
                p = deref(doc, p)
                if p.get("in") == "query":
                    info["query"].append(p.get("name"))
                elif p.get("in") == "body":
                    schema = deref(doc, p.get("schema") or {})
                    _absorb_body(doc, schema, info)
            if is_v3:
                rb = ((op.get("requestBody") or {}).get("content") or {}).get("application/json")
                if rb:
                    _absorb_body(doc, deref(doc, rb.get("schema") or {}), info)
            out[(method.upper(), path)] = info
    return out


def _absorb_body(doc: dict, schema: dict, info: dict) -> None:
    if schema.get("type") == "array":
        info["body_is_array"] = True
        schema = deref(doc, schema.get("items") or {})
    props = deref(doc, schema).get("properties") or {}
    info["body_fields"] = list(props.keys())
    info["body_required"] = list(schema.get("required") or [])


def norm(path: str) -> str:
    import re
    p = re.sub(r":([A-Za-z_][A-Za-z0-9_]*)", r"{\1}", path)
    return p.rstrip("/") or "/"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    catalog = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    docs, missing_docs = {}, []
    for svc, url in DOCS.items():
        doc = fetch(url)
        if doc:
            docs[svc] = extract(doc)
        else:
            missing_docs.append(svc)

    hints: dict[str, dict] = {}
    total = matched = 0
    for tool in catalog["tools"]:
        svc = tool["service"]
        for a in tool["actions"]:
            total += 1
            key = (a["method"].upper(), norm(a["path"]))
            got = (docs.get(svc) or {}).get(key)
            if not got:
                continue
            matched += 1
            entry = {}
            if got.get("query"):
                entry["query"] = got["query"]
            if got.get("body_fields"):
                entry["body_fields"] = got["body_fields"]
            if got.get("body_required"):
                entry["body_required"] = got["body_required"]
            if got.get("body_is_array"):
                entry["body_is_array"] = True
            if entry:
                hints[f'{tool["name"]}.{a["id"]}'] = entry

    print(f"[hints] 动作总数 {total}，命中文档 {matched}，覆盖 {matched / total:.0%}")
    if missing_docs:
        print(f"[hints] 缺文档的服务：{', '.join(missing_docs)}")
    if args.check:
        return 0

    HINTS.write_text(yaml.safe_dump({"hints": hints}, allow_unicode=True, sort_keys=True), encoding="utf-8")
    print(f"[hints] 已写入 {HINTS}（{len(hints)} 条）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
