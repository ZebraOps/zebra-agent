"""知识库检索/问答评测（Recall@5、MRR、拒答准确率、引用率）。

为什么要有这个脚本：调 chunk_size、换 embedding、加阈值之后，如果只能说「感觉好点了」，
那所有改动都没法验证。这个脚本给出一组固定问题的可比较数字。

用法：
  # 建评测语料（新建集合 ops-handbook，幂等：同名文档跳过）
  python deploy/scripts/kb-eval.py --seed

  # 跑评测：先跑「无阈值」当基线，再跑当前阈值
  python deploy/scripts/kb-eval.py --run --min-score 0.0  --label baseline
  python deploy/scripts/kb-eval.py --run --min-score 0.45 --label threshold-045

指标口径：
  Recall@5  期望文档是否出现在前 5 条命中里（检索层，不看答案）
  MRR@5     第一个命中期望文档的排名倒数（1.0 = 永远排第一）
  拒答准确率 负例被拒答的比例（知识库里确实没有答案的问题，必须拒答）
  误拒率    正例被拒答的比例（该答却没答）
  引用率    正例答案里出现 [n] 引用的比例
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = os.environ.get("ZEBRA_API", "http://127.0.0.1:4120")
USER = os.environ.get("ZEBRA_USER", "admin")
PASSWORD = os.environ.get("ZEBRA_PASSWORD", "admin")
COLLECTION_NAME = "ops-handbook"

# 结构更接近真实文档的扩展语料（多章节 + 表格 + 代码块），见 kb_corpus.py
try:
    from kb_corpus import DOCS as EXTRA_DOCS
except ImportError:                      # 脚本被从别的目录运行时，按文件位置加载
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("kb_corpus", Path(__file__).with_name("kb_corpus.py"))
    _mod = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    EXTRA_DOCS = _mod.DOCS

SEED_DOCS = [
    {
        "title": "数据库变更规范",
        "doc_type": "sop",
        "content": """# 数据库变更规范

## 适用范围
所有生产库的结构变更（DDL）与数据订正（DML）。

## 强制要求
1. 所有 DDL 必须通过迁移脚本执行，禁止手工在客户端敲 ALTER。
2. 大表加索引必须使用 `CREATE INDEX CONCURRENTLY`，避免长时间锁表。
3. 变更前必须导出受影响的表结构快照，命名为 `<库>-<表>-<日期>.sql`。
4. 数据订正必须先 SELECT 出影响行数，超过 1000 行需要二次审批。

## 回滚
每个迁移脚本必须配套一个 down 脚本。执行失败时先确认事务是否已提交，
已提交的部分用 down 脚本反向执行，禁止直接删表重建。
""",
    },
    {
        "title": "发布回滚 SOP",
        "doc_type": "sop",
        "content": """# 发布回滚 SOP

## 触发条件
发布后 15 分钟内错误率超过 1%，或健康检查连续 3 次失败，立即回滚。

## 步骤
1. 在发布中心找到该次部署任务，点击「回滚」。
2. 回滚使用「上一个成功版本」的镜像 tag，不要手工填 tag。
3. 回滚后观察 5 分钟：错误率、P99 延迟、Pod 就绪数。
4. 在事件中心记录回滚原因，关联到原发布单。

## 注意
回滚不会回滚数据库变更。如果本次发布包含迁移脚本，必须同时评估数据兼容性，
必要时先执行 down 脚本再回滚应用。
""",
    },
    {
        "title": "Kafka 消费者堆积处理",
        "doc_type": "guide",
        "content": """# Kafka 消费者堆积处理

## 判定
消费组 lag 持续 10 分钟上涨且消费速率低于生产速率，即为堆积。

## 排查顺序
1. 看消费速率：`kafka-consumer-groups.sh --describe --group <group>`。
2. 看是否有 rebalance：日志里出现 `Revoking previously assigned partitions` 说明在反复 rebalance。
3. 看单条处理耗时：下游接口 RT 升高会导致单条处理变慢，表现为消费速率下降而不是消费者挂了。
4. 看分区数：分区数小于消费者数时，多余的消费者空转，扩消费者无效。

## 处理
- 临时扩容消费者（不超过分区数）。
- 下游限流导致的，先降级非核心逻辑。
- 堆积超过 100 万条且业务允许丢弃时，走 skip 到最新位点，需要业务方确认。
""",
    },
    {
        "title": "Nginx 502 排查手册",
        "doc_type": "guide",
        "content": """# Nginx 502 排查手册

## 含义
502 表示网关从上游拿不到合法响应：上游没起来、端口不通、响应超时、或上游主动断开。

## 排查顺序
1. `error.log` 里看 `connect() failed (111: Connection refused)` → 上游没监听。
2. 出现 `upstream prematurely closed connection` → 上游进程崩溃或被 OOM kill。
3. 出现 `upstream timed out` → 调大 `proxy_read_timeout`，或查上游慢请求。
4. 检查上游 Pod 是否就绪：`kubectl get pods -o wide`，就绪数少于期望值时先看 readiness 探针。

## 常见误判
网关层 502 不代表应用有 bug，先确认上游端口是否有进程监听，再查应用日志。
""",
    },
    {
        "title": "MySQL 主从延迟处理",
        "doc_type": "guide",
        "content": """# MySQL 主从延迟处理

## 判定
`SHOW SLAVE STATUS` 中 `Seconds_Behind_Master` 持续大于 30 秒。

## 常见原因
1. 大事务：单条 UPDATE 影响几十万行，从库单线程回放跟不上。
2. 无主键表：从库回放需要全表扫描，务必保证每张表有主键。
3. 从库负载高：从库上有大量报表查询，抢占回放线程 CPU。
4. 并行复制未开启：`slave_parallel_workers=0` 时只能单线程回放。

## 处理
- 开启并行复制：`slave_parallel_type=LOGICAL_CLOCK`，`slave_parallel_workers=8`。
- 拆分大事务，每批不超过 5000 行。
- 报表查询迁到只读实例，避免和回放抢资源。
""",
    },
    {
        "title": "Pod OOMKilled 处理",
        "doc_type": "guide",
        "content": """# Pod OOMKilled 处理

## 判定
`kubectl describe pod` 的 Last State 显示 `Reason: OOMKilled`，退出码 137。

## 排查顺序
1. 确认是容器内存 limit 太小还是应用真的泄漏：看 `kubectl top pod` 的内存曲线是否单调上升。
2. 单调上升 → 大概率泄漏，抓 heap dump 分析。
3. 平稳但贴近 limit → 提高 limit，同时按 1.5 倍调整 request。
4. 检查是否被节点整体内存压力驱逐：`kubectl get events` 里 `Evicted` 与 OOMKilled 不是一回事。

## 注意
Java 应用要同时设置 `-Xmx` 小于容器 limit，否则 JVM 认为可用内存是整个节点，必然被 kill。
""",
    },
]

# 正例：question → 期望命中的文档标题（可以多个）
# 负例：expect 为空列表，要求拒答
EVAL_CASES = [
    # 精确事实
    {"q": "大表加索引要用什么语句？", "expect": ["数据库变更规范"], "type": "fact"},
    {"q": "发布后错误率超过多少要回滚？", "expect": ["发布回滚 SOP"], "type": "fact"},
    {"q": "Pod 退出码 137 是什么原因？", "expect": ["Pod OOMKilled 处理"], "type": "fact"},
    {"q": "Seconds_Behind_Master 大于多少算延迟？", "expect": ["MySQL 主从延迟处理"], "type": "fact"},
    # 同义改写（考验语义召回）
    {"q": "服务发版之后出问题怎么退回上一版？", "expect": ["发布回滚 SOP"], "type": "paraphrase"},
    {"q": "消息队列消费不过来怎么办？", "expect": ["Kafka 消费者堆积处理"], "type": "paraphrase"},
    {"q": "网关返回 502 但是应用没报错", "expect": ["Nginx 502 排查手册"], "type": "paraphrase"},
    {"q": "容器内存超了被杀死怎么排查", "expect": ["Pod OOMKilled 处理"], "type": "paraphrase"},
    {"q": "从库数据比主库慢很多", "expect": ["MySQL 主从延迟处理"], "type": "paraphrase"},
    {"q": "改表结构有什么规矩", "expect": ["数据库变更规范"], "type": "paraphrase"},
    # 专有名词 / 错误码：纯向量容易排错（实测 CONCURRENTLY 会把 MySQL 主从延迟排在数据库变更规范前面）
    {"q": "CONCURRENTLY 是什么时候用", "expect": ["数据库变更规范"], "type": "keyword"},
    {"q": "prematurely closed connection 是什么意思", "expect": ["Nginx 502 排查手册"], "type": "keyword"},
    {"q": "LOGICAL_CLOCK 怎么配", "expect": ["MySQL 主从延迟处理"], "type": "keyword"},
    {"q": "slave_parallel_workers 设多少合适", "expect": ["MySQL 主从延迟处理"], "type": "keyword"},
    # 跨文档（能命中任一相关文档即可，主测多集合召回）
    {"q": "发布包含数据库变更时回滚要注意什么", "expect": ["发布回滚 SOP", "数据库变更规范"], "type": "cross"},
    {"q": "上游超时和连接被拒分别怎么查", "expect": ["Nginx 502 排查手册"], "type": "cross"},
    # ── 扩展语料（12 篇真实结构的运维文档）──
    {"q": "灰度第一批要观察多久？", "expect": ["K8s 发布流程与灰度"], "type": "fact"},
    {"q": "liveness 探针能不能查数据库", "expect": ["K8s 发布流程与灰度"], "type": "fact"},
    {"q": "发布前怎么确认镜像能拉下来", "expect": ["K8s 发布流程与灰度"], "type": "paraphrase"},
    {"q": "只发 crumb 头为什么还是 403", "expect": ["Jenkins 流水线维护"], "type": "keyword"},
    {"q": "构建成功但镜像没更新是什么原因", "expect": ["Jenkins 流水线维护"], "type": "fact"},
    {"q": "告警规则为什么必须带 for", "expect": ["Prometheus 告警规则维护"], "type": "fact"},
    {"q": "变更窗口的告警怎么处理", "expect": ["Prometheus 告警规则维护"], "type": "paraphrase"},
    {"q": "maxmemory 用到多少就要处理", "expect": ["Redis 内存与淘汰策略"], "type": "fact"},
    {"q": "noeviction 下写入报错怎么办", "expect": ["Redis 内存与淘汰策略"], "type": "keyword"},
    {"q": "怎么找大 key", "expect": ["Redis 内存与淘汰策略"], "type": "paraphrase"},
    {"q": "proxy_read_timeout 建议设多少", "expect": ["Nginx 配置规范"], "type": "keyword"},
    {"q": "日志里该看哪个字段判断上游慢", "expect": ["Nginx 配置规范"], "type": "paraphrase"},
    {"q": "gzip 对图片要不要开", "expect": ["Nginx 配置规范"], "type": "fact"},
    {"q": "EXPLAIN 重点看哪几列", "expect": ["MySQL 慢查询与索引优化"], "type": "fact"},
    {"q": "大表加索引怎么避免锁表", "expect": ["MySQL 慢查询与索引优化"], "type": "paraphrase"},
    {"q": "批量导入后要不要 ANALYZE TABLE", "expect": ["MySQL 慢查询与索引优化"], "type": "keyword"},
    {"q": "单分片建议多大", "expect": ["ES 索引与查询性能"], "type": "fact"},
    {"q": "circuit_breaking_exception 怎么处理", "expect": ["ES 索引与查询性能"], "type": "keyword"},
    {"q": "备份为什么必须做恢复演练", "expect": ["备份与恢复演练"], "type": "paraphrase"},
    {"q": "RTO 是估出来的还是测出来的", "expect": ["备份与恢复演练"], "type": "fact"},
    {"q": "JWT 密钥多久轮换一次", "expect": ["安全基线与密钥轮换"], "type": "fact"},
    {"q": "密钥轮换的正确顺序", "expect": ["安全基线与密钥轮换"], "type": "paraphrase"},
    {"q": "P0 故障多久要响应", "expect": ["值班手册与故障分级"], "type": "fact"},
    {"q": "交接要写哪些内容", "expect": ["值班手册与故障分级"], "type": "paraphrase"},
    {"q": "CPU 到多少触发扩容", "expect": ["容量规划与扩容触发"], "type": "fact"},
    {"q": "Pod 都 Running 但新 Pod Pending 为什么", "expect": ["容量规划与扩容触发"], "type": "paraphrase"},
    {"q": "trace_id 有什么用", "expect": ["日志规范与检索"], "type": "fact"},
    {"q": "访问日志保留多久", "expect": ["日志规范与检索"], "type": "fact"},

    # 带代码块的文档（验证结构切片不会把命令切断）
    {"q": "CrashLoopBackOff 看哪个日志", "expect": ["K8s 常用排障命令"], "type": "keyword"},
    {"q": "怎么看一个应用所有副本的日志", "expect": ["K8s 常用排障命令"], "type": "paraphrase"},
    {"q": "rollout restart 会改镜像吗", "expect": ["K8s 常用排障命令"], "type": "fact"},
    {"q": "能不能 force push 到 main", "expect": ["Git 分支与发布分支规范"], "type": "fact"},
    {"q": "线上版本有问题主干上 revert 后重新发一版算回滚吗", "expect": ["Git 分支与发布分支规范"], "type": "paraphrase"},
    {"q": "tag 能不能用日期命名", "expect": ["Git 分支与发布分支规范"], "type": "fact"},

    # 难负例：知识库有同主题文档，但没有问的这个内容 —— 比「完全无关」更能测出检索的边界
    {"q": "Redis 集群怎么扩容", "expect": [], "type": "hard-negative"},
    {"q": "ES 冷热分层怎么配", "expect": [], "type": "hard-negative"},
    {"q": "MySQL 分库分表方案", "expect": [], "type": "hard-negative"},
    {"q": "K8s 集群怎么加节点", "expect": [], "type": "hard-negative"},
    {"q": "Jenkins 怎么安装插件", "expect": [], "type": "hard-negative"},
    {"q": "Nginx 怎么配 HTTPS 证书", "expect": [], "type": "hard-negative"},
    {"q": "告警怎么接入钉钉", "expect": [], "type": "hard-negative"},
    {"q": "Postgres 逻辑复制怎么配", "expect": [], "type": "hard-negative"},

    # 负例：知识库里没有
    {"q": "今天合肥天气怎么样？", "expect": [], "type": "negative"},
    {"q": "公司年会什么时候开？", "expect": [], "type": "negative"},
    {"q": "Python 的 GIL 是什么？", "expect": [], "type": "negative"},
    {"q": "报销流程怎么走？", "expect": [], "type": "negative"},
    {"q": "Redis 集群怎么扩容？", "expect": [], "type": "negative"},
    {"q": "如何申请办公电脑？", "expect": [], "type": "negative"},
]


def call(method: str, path: str, body=None, token: str | None = None, timeout: int = 180):
    req = urllib.request.Request(
        API + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})},
        method=method,
    )
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw[:300]}


def login() -> str:
    st, b = call("POST", "/rbac/login/access-token", {"username": USER, "password": PASSWORD})
    if st != 200:
        sys.exit(f"登录失败: {st} {b}")
    return b["data"]["token"]


def seed(token: str) -> int:
    st, b = call("GET", "/rag/collections?page=1&size=100", token=token)
    colls = b["data"]["records"]
    cid = next((c["collection_id"] for c in colls if c["name"] == COLLECTION_NAME), None)
    if cid is None:
        st, b = call("POST", "/rag/collections", {"name": COLLECTION_NAME, "description": "评测语料：六篇典型运维文档",
                                                 "chunk_size": 600, "chunk_overlap": 100}, token)
        if st not in (200, 201):
            sys.exit(f"建集合失败: {st} {b}")
        cid = b["data"]["collection_id"]
        print(f"新建集合 {COLLECTION_NAME} id={cid}")

    st, b = call("GET", f"/rag/documents?collection_id={cid}&page=1&size=100", token=token)
    existing = {d["title"] for d in b["data"]["records"]}
    added = 0
    for doc in (SEED_DOCS + EXTRA_DOCS):
        if doc["title"] in existing:
            continue
        st, b = call("POST", "/rag/documents", {
            "title": doc["title"], "content": doc["content"],
            "doc_type": doc["doc_type"], "collection_id": cid,
            # 不传 status：schema 只认 draft|published|archived，而检索只看 chunks。
            # 建完显式调 /process 切片，status 由服务端置为 processed。
        }, token)
        if st not in (200, 201):
            print(f"  ✗ {doc['title']}: {st} {str(b)[:100]}")
            continue
        doc_id = b["data"]["doc_id"]
        st2, b2 = call("POST", f"/rag/documents/{doc_id}/process", token=token)
        print(f"  ✓ {doc['title']} (doc {doc_id}) {b2.get('message', '')}")
        added += 1
    print(f"语料就绪：集合 {cid}，新增 {added} 篇，已有 {len(existing)} 篇")
    return cid


def run(token: str, min_score: float, cid: int | None, hybrid: bool = True, rerank: bool = True) -> dict:
    rows = []
    for case in EVAL_CASES:
        q = case["q"]
        # 检索指标：不带阈值（评测召回能力本身）
        params = {"q": q, "top_k": 5, "hybrid": "true" if hybrid else "false",
                  "rerank": "true" if rerank else "false"}
        if cid:
            params["collection_id"] = cid
        st, b = call("GET", "/rag/search?" + urllib.parse.urlencode(params), token=token)
        hits = (b.get("data") or {}).get("hits") or []
        titles = [h["title"] for h in hits]

        hit_rank = None
        if case["expect"]:
            for i, t in enumerate(titles, 1):
                if t in case["expect"]:
                    hit_rank = i
                    break

        # 答案层：带阈值的真实问答
        st, b = call("POST", "/rag/query", {
            "question": q, "top_k": 5, "min_score": min_score, "hybrid": hybrid, "rerank": rerank,
            **({"collection_ids": [cid]} if cid else {}),
        }, token)
        data = b.get("data") or {}
        answer = data.get("answer") or ""
        # 两种拒答都算数：低于阈值直接拒（服务端判），或模型看完资料说「没有相关资料」
        # 只认「服务端拒答」或「答案本身就是在说没有」：
        # 真实答案里也可能带一句「知识库中没有相关资料（关于 X 部分）」，按子串判会把正例算成拒答
        # 拒答判定看「答案开头有没有声明不覆盖」：模型常常先写「知识库中没有关于 X 的资料」，
        # 再补充相邻内容 —— 那仍然是正确拒答，不该因为后半段有字就被判成编造。
        head = answer[:120].replace(chr(10), "")
        refused = bool(data.get("refused")) or any(
            m in head for m in ("知识库中没有", "知识库里没有找到", "知识库中没有找到",
                                "知识库中未提及", "没有关于", "未提及")
        )
        has_cite = "[" in answer and "]" in answer

        rows.append({
            "q": q, "type": case["type"], "expect": case["expect"],
            "top5": titles, "hit_rank": hit_rank,
            "refused": refused, "has_cite": has_cite,
            "answer": answer[:120],
        })

    pos = [r for r in rows if r["expect"]]
    neg = [r for r in rows if not r["expect"]]
    summary = {
        "cases": len(rows),
        "recall_at_5": round(sum(1 for r in pos if r["hit_rank"]) / len(pos), 3) if pos else 0,
        "mrr_at_5": round(sum(1 / r["hit_rank"] for r in pos if r["hit_rank"]) / len(pos), 3) if pos else 0,
        "refusal_accuracy": round(sum(1 for r in neg if r["refused"]) / len(neg), 3) if neg else 0,
        "false_refusal": round(sum(1 for r in pos if r["refused"]) / len(pos), 3) if pos else 0,
        "citation_rate": round(sum(1 for r in pos if r["has_cite"] and not r["refused"]) / len(pos), 3) if pos else 0,
    }
    return {"summary": summary, "rows": rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", action="store_true", help="建评测语料集合")
    ap.add_argument("--run", action="store_true", help="跑评测")
    ap.add_argument("--min-score", type=float, default=None, help="本次评测使用的相似度阈值")
    ap.add_argument("--collection", type=int, default=None, help="只评测某个集合（默认评测语料集合）")
    ap.add_argument("--label", default="run", help="结果标签，用于输出文件名")
    ap.add_argument("--no-rerank", action="store_true",
                    help="关闭 rerank（只走融合顺序），用于量化 rerank 的收益")
    ap.add_argument("--no-hybrid", action="store_true",
                    help="检索指标走纯向量（不加关键词路），用于和混合检索对照")
    args = ap.parse_args()

    token = login()
    cid = args.collection
    if args.seed:
        cid = seed(token)
        if not args.run:
            return
    if not args.run:
        ap.print_help()
        return

    if cid is None:
        st, b = call("GET", "/rag/collections?page=1&size=100", token=token)
        cid = next((c["collection_id"] for c in b["data"]["records"] if c["name"] == COLLECTION_NAME), None)
        if cid is None:
            sys.exit("没找到评测集合，先跑 --seed")

    ms = args.min_score if args.min_score is not None else 0.45
    result = run(token, ms, cid, hybrid=not args.no_hybrid, rerank=not args.no_rerank)
    out_dir = Path(__file__).resolve().parents[2] / "logs" / "kb-eval"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{args.label}.json"
    out.write_text(json.dumps({"min_score": ms, "hybrid": not args.no_hybrid, **result},
                              ensure_ascii=False, indent=2), encoding="utf-8")

    s = result["summary"]
    print(f"\n=== min_score={ms}  {args.label} ===")
    print(f"  用例 {s['cases']}   Recall@5={s['recall_at_5']:.1%}   MRR@5={s['mrr_at_5']:.3f}")
    print(f"  拒答准确率={s['refusal_accuracy']:.1%}   误拒率={s['false_refusal']:.1%}   引用率={s['citation_rate']:.1%}")
    print("\n  未命中/异常明细:")
    for r in result["rows"]:
        if r["expect"] and not r["hit_rank"]:
            print(f"   ✗ 漏召回 [{r['type']:10}] {r['q']}  期望={r['expect']} 实际={r['top5']}")
        if not r["expect"] and not r["refused"]:
            print(f"   ✗ 未拒答 [{r['type']:10}] {r['q']} → {r['answer'][:60]}")
    print(f"\n  明细已写入 {out}")


if __name__ == "__main__":
    main()
