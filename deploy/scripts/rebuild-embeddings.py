"""换 embedding 模型后，全量重建切片向量。

为什么需要这个脚本：`chunks.embedding` 里的向量是「某个模型」在「某个向量空间」里的坐标。
换了模型之后，旧向量和新查询向量根本不可比——混在一起检索不会报错，只会给出随机结果。
系统已经会在入库时拦下这种混用（409），但**拦下不等于修好**，得有人真的把全量重嵌一遍。

用法：

    # 1) 先看现状（不动数据）
    python deploy/scripts/rebuild-embeddings.py

    # 2) 确认要重建，再执行
    python deploy/scripts/rebuild-embeddings.py --apply

    # 只重建某个集合
    python deploy/scripts/rebuild-embeddings.py --apply --collection 3

它做的事：对每篇文档调 `POST /rag/documents/{id}/process?force=true`
（force = 先删该文档切片再整篇重嵌），最后回读 /health 确认 `embedding_consistent=true`。

注意：重建期间库内是「半新半旧」，检索结果不可信——挑没人用的时候跑。
23 篇 / 80 块实测 10 秒级。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("ZEBRA_API", "http://127.0.0.1:4120")
# /health 是 RAG 服务的根路径（不挂在 /api 下），经网关走不到，直连 4124 取
RAG_BASE = os.environ.get("ZEBRA_RAG", "http://127.0.0.1:4124")
USER = os.environ.get("ZEBRA_USER", "admin")
PASSWORD = os.environ.get("ZEBRA_PASSWORD") or "admin"


def call(method: str, path: str, body=None, token: str | None = None, timeout: int = 180):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json",
                 **({"Authorization": "Bearer " + token} if token else {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "ignore")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"raw": raw[:300]}


def login() -> str:
    st, b = call("POST", "/rbac/login/access-token", {"username": USER, "password": PASSWORD})
    if st != 200:
        sys.exit(f"登录失败：{st} {b}")
    return b["data"]["token"]


def health(token: str) -> dict:
    """直连 RAG 取 /health（网关只反代 /api/*，根路径的 health 到不了）。"""
    url = RAG_BASE + "/health"
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            return json.loads(r.read().decode())
    except Exception as exc:                      # noqa: BLE001
        sys.exit(f"取 {url} 失败：{exc}（确认 RAG 在跑，或用 ZEBRA_RAG 指定地址）")


def documents(token: str) -> list[dict]:
    out: list[dict] = []
    page = 1
    while True:
        st, b = call("GET", f"/rag/documents?page={page}&size=100", token=token)
        if st != 200:
            sys.exit(f"拉文档列表失败：{st} {b}")
        data = b.get("data") or {}
        rows = data.get("records") or data.get("items") or []
        out.extend(rows)
        if len(rows) < 100:
            break
        page += 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真的重建（默认只打印计划）")
    ap.add_argument("--collection", type=int, default=None, help="只重建某个集合")
    args = ap.parse_args()

    token = login()
    h = health(token)
    current = h.get("embedding_model")
    print("=== 当前状态 ===")
    print(f"  embedding 模型   : {current}（{h.get('embedding_dim')} 维）")
    print(f"  库里用过的模型   : {h.get('chunk_models')}")
    print(f"  待重建切片数     : {h.get('stale_chunks')}")
    print(f"  一致性           : {'✅ 一致' if h.get('embedding_consistent') else '❌ 存在旧模型向量'}")

    docs = documents(token)
    if args.collection:
        docs = [d for d in docs if d.get("collection_id") == args.collection]
    print(f"\n=== 计划重建 {len(docs)} 篇文档 ===")
    for d in docs[:10]:
        print(f"  #{d['doc_id']:>3} {d.get('title', '')[:40]}")
    if len(docs) > 10:
        print(f"  … 其余 {len(docs) - 10} 篇")

    if not args.apply:
        print("\n这是**计划**，没有动数据。确认后加 --apply 执行。")
        return 0

    t0 = time.time()
    ok = failed = 0
    for d in docs:
        st, b = call(
            "POST",
            f"/rag/documents/{d['doc_id']}/process?force=true",
            {}, token,
        )
        if st == 200:
            ok += 1
            print(f"  ✅ #{d['doc_id']:<4} {b.get('message', '')}")
        else:
            failed += 1
            msg = (b.get("message") or b.get("detail") or str(b))[:160]
            print(f"  ❌ #{d['doc_id']:<4} HTTP {st} {msg}")

    h2 = health(token)
    print(f"\n=== 结果：成功 {ok} / 失败 {failed}，用时 {time.time() - t0:.1f}s ===")
    print(f"  一致性：{'✅ 全部为 ' + str(h2.get('embedding_model')) if h2.get('embedding_consistent') else '❌ 仍有 ' + str(h2.get('stale_chunks')) + ' 个旧向量切片'}")
    print("  下一步：重跑评测确认效果 —— python deploy/scripts/kb-eval.py --run --label post-rebuild")
    return 0 if failed == 0 and h2.get("embedding_consistent") else 1


if __name__ == "__main__":
    sys.exit(main())
