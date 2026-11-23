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
import urllib.error
import urllib.request

BASE = os.environ.get("ZEBRA_API", "http://127.0.0.1:4120").rstrip("/")
AGENT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SECRETS = os.path.join(AGENT, "deploy", "local", "secrets.env")
MIN_QUERIES = 5          # 少于这个数不判（单次拒答就会让比率 100%，属于噪声）
MAX_REFUSED_RATE = 0.25
MIN_TOP_SCORE = 0.50
MAX_P95_RATIO = 2.0


def _load_secrets() -> None:
    """把 deploy/local/secrets.env 的 ADMIN_USER / ADMIN_PASS 灌进环境变量。

    为什么必须读文件：脚本是 cron 里无人值守跑的，环境变量没人导出；
    而 admin 口令 2026-11-23 起改成了 admin123，写死默认 admin 就会在
    换口令那天 400「用户名或密码错误」——那天就是这么红的。
    口令只存在这个 gitignored 文件里，脚本不落盘。
    """
    if not os.path.exists(SECRETS):
        return
    for line in open(SECRETS, encoding="utf-8"):
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):]
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def login() -> str:
    _load_secrets()
    user = os.environ.get("ZEBRA_USER") or os.environ.get("ADMIN_USER") or "admin"
    pwd = os.environ.get("ZEBRA_PASS") or os.environ.get("ADMIN_PASS")
    if not pwd:
        raise SystemExit("❌ 没有可用口令：deploy/local/secrets.env 缺 ADMIN_PASS，环境变量也没给")
    body = json.dumps({"username": user, "password": pwd}).encode()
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
    # 无人值守跑的时候，traceback 不是人看的东西：压成一行「❌ 原因」，cron 才报得准
    try:
        sys.exit(main())
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = json.loads(e.read().decode()).get("message") or ""
        except Exception:  # noqa: BLE001
            pass
        print(f"❌ 接口报错 HTTP {e.code} {e.reason}" + (f"：{detail}" if detail else "")
              + f"（{BASE}）")
        sys.exit(2)
    except urllib.error.URLError as e:
        print(f"❌ 服务连不上 {BASE}：{e.reason}")
        sys.exit(2)
