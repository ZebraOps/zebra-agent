#!/usr/bin/env python3
"""知识库质量体检：把「今天答得怎么样」变成一句话结论，红则退出码 1。

判据（阈值都写在文件顶部，改的时候一眼能看到）：
- 拒答率 > 25%            → 语料覆盖不足，或有人开始问语料之外的问题
- top1 均值 < 0.50        → 「勉强召回」，答案质量已经在下滑
- p95 耗时 > 2 倍基线      → rerank/模型变慢，或数据库在抖

为什么要有它：知识库出问题从来不会报错，只会「答案越来越不准」。
没人天天去看板，所以必须有一条主动跑、会说话的检查。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

BASE = os.environ.get("ZEBRA_API", "http://127.0.0.1:4120").rstrip("/")
MIN_QUERIES = 5          # 少于这个数不判（单次拒答就会让比率 100%，属于噪声）
MAX_REFUSED_RATE = 0.25
MIN_TOP_SCORE = 0.50
MAX_P95_RATIO = 2.0


def login() -> str:
    body = json.dumps({"username": os.environ.get("ZEBRA_USER", "admin"),
                       "password": os.environ.get("ZEBRA_PASS", "admin")}).encode()
    req = urllib.request.Request(BASE + "/rbac/login/access-token", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())["data"]["token"]


def get(path: str, token: str):
    req = urllib.request.Request(BASE + path, headers={"Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode()).get("data")


def main() -> int:
    token = login()
    today = get("/rag/metrics/summary?days=1", token) or {}
    week = get("/rag/metrics/summary?days=7", token) or {}
    cur, base = today.get("current") or {}, week.get("previous") or {}

    q = int(cur.get("queries") or 0)
    if q < MIN_QUERIES:
        print(f"ℹ️ 近 24 小时问答 {q} 次（< {MIN_QUERIES}），数据太少不判")
        return 0

    problems = []
    refused = cur.get("refused_rate")
    if refused is not None and refused > MAX_REFUSED_RATE:
        problems.append(f"拒答率 {refused:.0%} > {MAX_REFUSED_RATE:.0%}")

    top = cur.get("avg_top_score")
    if top is not None and top < MIN_TOP_SCORE:
        problems.append(f"top1 均值 {top:.3f} < {MIN_TOP_SCORE}")

    p95, base_p95 = cur.get("p95_ms"), base.get("p95_ms")
    if p95 and base_p95 and p95 > base_p95 * MAX_P95_RATIO:
        problems.append(f"p95 {p95}ms > {MAX_P95_RATIO:.0f}× 基线 {base_p95}ms")

    head = (f"近 24 小时 {q} 次问答：拒答 {refused if refused is not None else '—'}"
            f"，top1 {top if top is not None else '—'}，p95 {p95 or '—'}ms")
    if problems:
        print(f"❌ 知识库质量告警\n{head}\n- " + "\n- ".join(problems))
        print("\n处置建议：拒答率高→看「评测候选」里差评问的是什么；top1 低→检查切分/检索；p95 高→看 rerank 与模型延迟。")
        return 1
    print(f"✅ {head}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
