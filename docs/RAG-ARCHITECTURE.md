# RAG 当前架构（2026-11-16 实测）

四张图，按「写 → 读 → 出 → 部署」拆开。每张不超过 9 个节点——**一张图讲清楚一条路径**，比一张 20 节点的全景图有用。

图源（可改字重出）：`docs/diagrams/rag/*.json` → `node seecode.mjs render <json>` → `export --formats png`。

---

## 一、全景（一张图看完整条链）

```mermaid
flowchart TB
  subgraph W["写：入库"]
    A1[Admin 4120 编辑文档] --> A2[网关 4121 /rag]
    A2 --> A3[RAG 4124 /api/documents]
    A3 --> A4[结构切片 500/50<br/>标题层级 · 代码块/表格整块]
    A4 --> A5{全库模型校验}
    A5 -- 模型不一致 --> A9[409 + 修法提示]
    A5 -- 一致 --> A6[内容比对<br/>复用未变块]
    A6 --> A7[embedding<br/>text-embedding-v4 1536维 批10]
    A7 --> A8[(chunks<br/>vector 1536 + gin_trgm)]
    A3 --> A10[(document_versions<br/>全量快照)]
  end

  subgraph R["读：检索"]
    B1[提问] --> B2{并行召回}
    B2 --> B3[向量路<br/>pgvector 余弦]
    B2 --> B4[关键词路<br/>pg_trgm]
    B3 --> B5[加权 RRF<br/>k=60 · 强词条置顶]
    B4 --> B5
    B5 --> B6[rerank<br/>gte-rerank-v2]
    B6 --> B7{阈值 0.45}
    B7 -- 全部低于 --> B8[拒答<br/>给分数与理由]
    B7 -- 通过 --> B9[top 5 片段]
  end

  subgraph G["出：生成"]
    C1["[n]《标题》拼上下文<br/>MD5 去重"] --> C2[glm-5.2]
    C2 --> C3[要求每条结论标 [n]]
    C3 --> C4[SSE: sources→delta→done]
    C3 --> C5[(query_history)]
  end

  A8 --> B3
  A8 --> B4
  B9 --> C1
  C4 --> D1[问答页 / 小马]
```

---

## 二、入库链路（写）

![入库链路](diagrams/rag/d1-ingest.png)

| 节点 | 真实位置 | 关键参数 |
|---|---|---|
| 文档编辑 | ZebraAdmin `:4120` | CodeMirror 正文编辑器 |
| 网关 | ZebraGateway `:4121`，`service_routes.prefix=/rag → host.docker.internal:4124`，`rewrite=/api` | 平台惯例：直连 4124 只用于排障 |
| RAG 接口 | `app/api/v1/endpoints/{documents,upload,chunks}.py` | 16 条业务接口 |
| 结构切片 | `app/core/rag/chunking.py::StructureChunker` | `chunk_size=500`、`overlap=50`、标题路径前缀 `《A > B》` |
| 内容比对 | `app/core/rag/pipeline.py::process_document` | 按 `content` 精确匹配复用（`deque` 按重数），实测改一节 4 块 → 复用 3 / 新嵌 1 |
| 全库模型校验 | 同上 + `app/core/rag/errors.py` + `app/main.py` handler | 库里存在别的模型的向量 → **409**，带修法 |
| 向量化 | `app/core/rag/embeddings_tencent.py::embed_batch` | `text-embedding-v4`、**1536 维**（显式传 `dimensions`）、单请求 ≤10 条 |
| chunks | PostgreSQL `:15432` | `embedding vector(1536)` + `gin(content gin_trgm_ops)` |
| 版本快照 | `app/core/rag/versions.py` | 每次写入存全量，`source ∈ {create,update,backfill,restore}` |

> 两个「不报错」的坑就在这条链上：代码块/表格整块丢失（`_pack` 少了 append）、同文重复块被吞（`dict` 复用池）。都靠单测兜住，见 `tests/test_chunking.py`、`tests/test_ingest.py`。

---

## 三、检索链路（读）

![检索链路](diagrams/rag/d2-retrieval.png)

| 环节 | 真实位置 | 关键参数 |
|---|---|---|
| 并行召回 | `app/core/rag/hybrid.py::hybrid_search` | 向量路 `ORDER BY embedding <=> q`；关键词路 `pg_trgm` + 强词条档 |
| RRF 融合 | 同上 `rrf_fuse` | `Σ w/(60+rank)`，平手用 `chunk_id` 定序（否则同一问题两次不同答案） |
| rerank | `app/core/rag/rerank.py` | `gte-rerank-v2`，`https://dashscope.aliyuncs.com/api/v1/services/rerank/...`，失败**静默退回融合顺序** |
| 阈值 | `app/core/rag/pipeline.py` | `MIN_SCORE=0.45`（平台配置可改），低于直接拒答、不调模型 |
| 输出 | `pipeline.query` | `top_k` 默认 10（可调），每块带 `score` / `via` / `rerank_score` / `heading_path` |

**实测（64 用例）**：纯向量 Recall 98% / MRR 0.913 → 混合 100% / 0.922 → +rerank **100% / 0.967**；误拒率 6% → 0% → 0%。

---

## 四、生成与输出

![生成与输出](diagrams/rag/d3-generation.png)

| 环节 | 真实位置 | 关键参数 |
|---|---|---|
| 上下文 | `pipeline.query` | `[n] 《标题》` 编号 + MD5 去重 + 只取 top N |
| 生成 | `app/core/rag/llm_client.py` | `glm-5.2`（百炼兼容模式），prompt 要求「只依据资料 / 标引用 / 不粘原文」 |
| 引用与拒答 | 同上 + `pipeline` | 拒答时前端显示「最相关片段 21% < 阈值 45%」 |
| 流式 | `app/api/v1/endpoints/query.py::rag_query_stream` | `sources → delta×N → done`，拒答只发 `refused + done`；首字实测 1.3–3.5s |
| 落库 | `query_history` | 流式路径在流结束后写，失败只告警不影响已推送内容 |

---

## 五、部署与依赖

![部署与依赖](diagrams/rag/d4-deployment.png)

| 组件 | 端口 | 说明 |
|---|---|---|
| ZebraAdmin | 4120 | 问答页 / 文档页 / 召回调试页 |
| ZebraGateway | 4121 | `/rag` 反代 + on-behalf-of 鉴权，权限走 RBAC |
| ZebraRAG | 4124 | 本服务（FastAPI + asyncpg + pgvector） |
| 小马 | 4126 | 通过 MCP 调 `rag_query` / `rag_documents` / `rag_document_create` |
| PostgreSQL | 15432 | 库 `zebra_rag`；`vector` + `pg_trgm` 两个扩展 |
| platform_config | （zebra_cicd 库） | **23 项**，30 秒热拉到 RAG（`remote_config.KEY_MAP`） |
| 百炼 | 外网 | 三模型同一把 key：embedding / rerank / glm |
| 模型桩 | 4199 | 离线联调用的确定性替身（词袋哈希，**不能用来评估检索质量**） |

> 视角差异：网关是流量入口，但**部署上 RAG 是独立进程**，直连 4124 能绕过鉴权——只在排障时用。

---

## 六、这张图背后的真实数字（2026-11-16）

| 项 | 值 | 怎么核的 |
|---|---|---|
| 语料 | 23 篇 / 80 块 / 12,975 字 | `select count(*), sum(length(content)) from chunks` |
| 向量维度 | 1536，全库一致 | `select distinct vector_dims(embedding)` |
| 块所属模型 | 全部 `text-embedding-v4` | `chunks.embedding_model` |
| 评测 | Recall 100% / MRR 0.967 / 拒答 100% / 误拒 0% | `logs/kb-eval/v10-chunker-fix.json` |
| 全量重建 | 23 篇 10.5 秒 | `rebuild-embeddings.py --apply` |
| 单测 | 106 passed | `pytest -q`（需 `PG_SERVER=127.0.0.1:15432`） |
| 接口 | 16 条业务接口 | `/openapi.json`（18 个路径含 `/` 与 `/health`） |
