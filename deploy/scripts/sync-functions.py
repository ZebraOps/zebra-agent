#!/usr/bin/env python3
"""把各服务的真实路由同步成 RBAC 功能点（多源）。

为什么需要这个脚本：`POST /rbac/functions/sync` 本身是通用的（收一个 FunctionSyncItem 数组），
但过去只有人手工把 **CICD 一家**的 `meta/routes` 灌进去，于是其他服务（先是 RAG）的新接口
永远进不了 `functions` 表 —— 症状是「超管能用、普通用户一律 403，而且授权页里根本找不到这些功能点」。

用法：
    python deploy/scripts/sync-functions.py            # 同步（幂等）
    python deploy/scripts/sync-functions.py --dry-run  # 只打印将要写入的数量

退出码：0 成功；1 有服务取不到路由（其余照常写入，但会打印失败项）。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

GATEWAY = "http://127.0.0.1:4120"
RAG_DIRECT = "http://127.0.0.1:4124"
ADMIN_USER = "admin"
ADMIN_PASS = "admin"

# (名字, 取路由的 URL, 是否需要 token)
SOURCES = [
    ("cicd", "http://127.0.0.1:4120/cicd/api/meta/routes", True),
    ("rag", "http://127.0.0.1:4124/api/meta/routes", False),
]


def http(method: str, url: str, body=None, token: str | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def login() -> str:
    return http("POST", f"{GATEWAY}/rbac/login/access-token",
                {"username": ADMIN_USER, "password": ADMIN_PASS})["data"]["token"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    token = login()
    merged: dict[tuple[str, str], dict] = {}
    failed: list[str] = []

    for name, url, need_token in SOURCES:
        try:
            res = http("GET", url, token=token if need_token else None)
            items = res.get("data") or []
            for it in items:
                method = (it.get("method_type") or "").upper()
                uri = it.get("uri") or ""
                if not method or not uri:
                    continue
                merged[(method, uri)] = {
                    "func_name": it.get("func_name") or f"{method} {uri}",
                    "uri": uri,
                    "method_type": method,
                    "group_name": it.get("group_name") or name,
                }
            print(f"[{name}] 取到 {len(items)} 条路由")
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as e:
            failed.append(f"{name}: {e}")
            print(f"[{name}] 取路由失败：{e}")

    payload = sorted(merged.values(), key=lambda x: (x["uri"], x["method_type"]))
    print(f"合并去重后 {len(payload)} 条")
    if args.dry_run:
        by_group: dict[str, int] = {}
        for it in payload:
            by_group[it["group_name"]] = by_group.get(it["group_name"], 0) + 1
        for g, n in sorted(by_group.items()):
            print(f"  {g}: {n}")
        return 0 if not failed else 1

    res = http("POST", f"{GATEWAY}/rbac/functions/sync", payload, token)
    data = res.get("data") or {}
    print(f"同步完成：created={data.get('created')} updated={data.get('updated')} "
          f"skipped={data.get('skipped')} message={res.get('message')}")

    # 回读：确认 /rag/* 真的进库了
    funcs = http("GET", f"{GATEWAY}/rbac/functions?size=1000", token=token).get("data") or {}
    records = funcs.get("records") or []
    rag = [f for f in records if (f.get("uri") or "").startswith("/rag/")]
    print(f"回读：功能点总数 {len(records)}，其中 /rag/* 共 {len(rag)} 条")
    if failed:
        print("有源失败：" + "; ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
