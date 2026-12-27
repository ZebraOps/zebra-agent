# ZebraAgent

[English](./README.en.md) | 中文

ZebraOps 的 **AI Native 层**：受治理的 MCP 工具面 + Incident 状态机 + 知识库 RAG + 运维助手「小马」。

核心主张：不做「让模型直接操作生产」，而是先让 **工具可授权、动作可验证、决策可回放**，再谈自愈。

> 想直接看跑起来的样子：项目介绍 + 一条命令起的演示栈位于
> **[`../zebraops`](https://github.com/ZebraOps/zebraops)（项目门面与同步演示栈，源仓 [`zebra-demo`](https://github.com/ZebraOps/zebra-demo)）**（`bash demo/up.sh`）。本仓库只放 AI 层服务实现与架构文档。

<!-- zebra-platform-map: 各仓库同一份，改一处要跟着改其余 10 个 -->
> **ZebraOps 平台仓库导航（11 个公开仓，Apache-2.0）。** 官网 <https://zops.org.cn> · 系统文档 <https://zops.org.cn/docs> · 一条命令起全套演示见 [zebraops](https://github.com/ZebraOps/zebraops)（源仓 [ZebraDemo](https://github.com/ZebraOps/zebra-demo)）

| 仓库 / 服务 | 职责 | 端口 |
| --- | --- | --- |
| [ZebraGateway](https://github.com/ZebraOps/zebra-gateway) | 唯一入口：JWT 认证、动态路由、白名单、访问日志 | 4121 |
| [ZebraRBAC](https://github.com/ZebraOps/zebra-rbac) | 用户 / 部门 / 角色 / 权限点 / 菜单树 | 4122 |
| [ZebraCICD](https://github.com/ZebraOps/zebra-cicd) | 应用、构建、发布、K8s 集群与主机 | 4123 |
| [ZebraRAG](https://github.com/ZebraOps/zebra-rag) | 知识库、切片、检索、评测 | 4124 |
| [**ZebraAgent**](https://github.com/ZebraOps/zebra-agent) | 智能体控制面、MCP 工具面、小马助手 | 4125 / 4126 |
| [ZebraAlert](https://github.com/ZebraOps/zebra-alert) | 告警接入、归一、降噪、值班、事件 | 4127 |
| [ZebraJob](https://github.com/ZebraOps/zebra-job) | 调度内核、多步编排、审批、重试 | 4128 |
| [ZebraAdmin](https://github.com/ZebraOps/zebra-admin) | 管理控制台（React，唯一前端） | 4120 |
| [ZebraWeb](https://github.com/ZebraOps/zebra-web) | 对外官网与系统文档（静态多页，双语） | — |
| [ZebraDemo](https://github.com/ZebraOps/zebra-demo) | 一键演示栈源仓（13 容器编排、种子、验收） | 8080 (demo) |
| [zebraops](https://github.com/ZebraOps/zebraops) | 项目门面、架构与运维总文档、同步演示栈 | — |

## 🎯 三个目标（当前实现程度）

| 目标 | 现状 |
|---|---|
| 整个平台 AI Native，可接不同模型 | ✅ 模型存 DB（Fernet 密文），`/agent/models` 可热切并配主备容灾（`fallback_model_id`，429/5xx 自动降级重试）；默认 `deepseek-flash`，实测跑通 `glm-5.2`（百炼兼容模式）与本地桩 `stub-1` |
| 全局可召唤运维助手小马 | ✅ 侧边抽屉全局可用（支持四类现场带 `[现场证据]` 一键唤起排障），按用户隔离会话；67 个契约工具（338 个动作）+ 4 个控制面工具 + 1 个 `rag_query` = 72 个 MCP 工具 |
| 可管理 skill / MCP / 模型 / 配置 | ✅ 能力管理（11 项内置 Skill + 工具白名单 + 四层权限爆炸半径透视）、20 套标准预案资产包与干跑演练、外部 MCP 常驻会话、全渠道账单预算熔断、平台配置中心 `/settings`（35 项） |

## ❓ 它解决什么问题

传统运维 AI 的两种失败方式：

1. **给模型一个超管账号** —— 它做对了没人知道，做错了没人拦得住。
2. **只做只读问答** —— 有用但有限，真正耗人的是「改配置、重启服务」这类写操作。

ZebraAgent 的做法是：模型只能通过**登记过的工具**动手，每个写操作都套 **dry-run → 人工审批 → 执行 → Verify → 可回滚**，每一步落 `trace_id` 审计；授权用**发起人**的权限（on-behalf-of JWT），模型永远不会比操作它的人权限更大。

## 🧭 在平台中的位置

```text
              ┌───────────────────────────────┐
ZebraAdmin ──▶│ 小马 (assistant :4126)         │
  (Xiaoma     │  loop / context / tools        │
   Drawer)    └───────────┬───────────────────┘
                          │ MCP (stdio)
              ┌───────────▼───────────────────┐        ┌────────────────────┐
              │ MCP server (72 MCP tools)     │◀──────▶│ 外部 MCP 服务器     │
              │ 67 契约/338 动作 + 4 控制 + 1 │常驻会话│ stdio / http       │
              └───────────┬───────────────────┘        │ 工具名 mcp_<srv>__x│
                          │ on-behalf-of JWT           └────────────────────┘
              ┌───────────▼───────────────────┐
              │ ZebraGateway :4121            │──▶ RBAC :4122 / CICD :4123 / RAG :4124
              │                               │──▶ Alert :4127 / Job :4128
              └───────────┬───────────────────┘
                          │
              ┌───────────▼───────────────────┐        ┌────────────────────┐
              │ agent_api :4125 (控制面)       │◀──────▶│ platform_config    │
              │ 事件/审批/拓扑/观察窗/预案/设置│        │ 35 项，30s 热生效   │
              └───────────────────────────────┘        └────────────────────┘
```

## 📁 目录结构

```text
ZebraAgent/
├── assistant/            # 小马 runtime：loop / context / tools / 会话 / 记忆 / 全渠道计费与预算 / 爆炸半径透视 / 平台配置
├── mcp_server/zebra_mcp/ # MCP 工具面：registry / store / approvals / rollback / catalog
│   ├── control_tools.py  #   控制面工具（4 个：incident_list / incident_open / incident_advance / approval_list）
│   └── knowledge_tools.py#   知识库工具（1 个：仅 rag_query）
├── agent_api/            # 控制面 HTTP：事件升级与复盘草稿、审批、动态服务拓扑、发布观察窗守卫、标准预案资产包与干跑、/api/settings
├── contracts/            # 路由与权限契约（routes_actual.yaml + check_contracts.py 校验）
├── scripts/              # extract_routes.py 等跨仓路由抽取脚本
├── db/                   # 审计、能力、记忆、审批、事件、platform_config 等建表脚本
├── tools/                # catalog.yaml / verify_rules*.yaml / rollback_rules.yaml + 生成器
│                         # + stub_model_server.py（本地 OpenAI 兼容桩，含向量与 rerank 接口）
├── deploy/
│   ├── local/start-all.ps1   # 本地全栈一条命令起（约 40–45s，端口见下表）
│   ├── scripts/              # check-all / agent-eval / seed-playbooks-and-skills / kb-eval / kb_corpus / check-settings-keys …
│   └── docker-compose.*.yml  # infra / services
├── eval/                 # 小马评测集
├── tests/                # pytest（127 个单测，部分需 JWT_SECRET 等环境变量）
├── skills/               # 11 项内置排障技能（可通过 seed-playbooks-and-skills.py 同步至 DB）
└── docs/                 # ARCHITECTURE / AI-NATIVE / CAPABILITY-PLAN / SYSTEM-MAP / KNOWN-ISSUES
```

## 🚧 五条地基约束（任何代码不得绕过）

1. **agent 不直连数据库、不直连 K8s** —— 一切动作必须是一次工具调用。
2. **授权在 Gateway** —— 工具调用带 on-behalf-of JWT，用**发起人**权限求交集。
3. **写操作必须 dry-run + 审批 + Verify + 回滚声明**，缺一项不给模型调用资格。
4. **每个决策落 trace 与审计**（`trace_id` 贯穿 plan → tool → result → verify）。
5. **审批必须人工** —— 没有 `approval_decide` 工具，否则等于自己批自己。

## 🚀 快速开始（本地全栈）

```powershell
# 依赖：Docker Desktop、Python 3.11+、kind（K8s 演练用）、Node 18+
# 前提：其余平台仓库（ZebraGateway / ZebraRBAC / ZebraCICD / ZebraRAG / ZebraAlert / ZebraJob / ZebraAdmin）
#       克隆在同一目录下，并通过 ZEBRAOPS_ROOT 指定该目录（默认 F:/code/zebraops）

# 1) 初始化本地环境变量（首次克隆必做，否则 PG_SERVER 会回退到默认地址）
Copy-Item deploy/.env.example deploy/.env
Copy-Item deploy/local/stack.env.example deploy/local/stack.env

# 2) 一条命令拉起全栈（自动拉起 Docker 基础设施/网关/CICD、Python 微服务与前端 Vite :4120）
$env:ZEBRAOPS_ROOT = "F:/code/zebraops"      # 按实际父目录修改
$env:ZEBRAAGENT_ROOT = (Get-Location).Path
powershell -NoProfile -ExecutionPolicy Bypass -File deploy/local/start-all.ps1
```

若只需单独跳过容器或前端，可加 `-SkipDocker` 或 `-SkipFrontend`；冷启动停止：`deploy/local/stop-all.ps1`。`start-all.ps1` 会等每个端口真的监听上再报成功，全程约 40–45 秒。

> `agent_api` 必须**从仓库根**用 `-m uvicorn agent_api.app:app` 启动；在 `agent_api/` 目录里用 `app:app` 会报 `attempted relative import with no known parent package`。

### 端口

| 端口 | 服务 | 说明 |
|---|---|---|
| 4120 | ZebraAdmin | Vite 前端控制台 |
| 4121 | ZebraGateway | 鉴权 + 反代（`/rbac` `/cicd` `/rag` `/alert` `/job` `/agent/api` `/assistant`） |
| 4122 | ZebraRBAC | 身份与权限 |
| 4123 | ZebraCICD | 发布 / K8s（容器 `zebra-cicd`） |
| 4124 | ZebraRAG | 知识库（切片 / 检索 / 流式问答） |
| 4125 | agent_api | 控制面：事件升级 / 审批 / 动态拓扑 / 发布观察窗 / 预案干跑 / 复盘沉淀 / settings |
| 4126 | 小马 | assistant runtime（SSE） |
| 4127 | ZebraAlert | 告警接入 / 归一 / 降噪 / 值班 / 预案点火 |
| 4128 | ZebraJob | 调度内核：cron / 多步编排 / 审批 / 风险定档 |
| 18080 | zebra-edge | 统一入口（nginx） |
| 15432 | PostgreSQL 16 | 宿主端口（容器内 5432），6 个业务库 `zebra_{rbac,gateway,cicd,rag,alert,job}`（+ 默认 `postgres` 库，实例共 7 库） |
| 6379 | Redis | CICD 异步任务队列与缓存 |
| 9080 | Jenkins | 构建流水线 |
| 5000 | registry | 镜像仓库 |
| 4199 | StubModel | 本地模型桩（embedding / chat / rerank） |

> CICD 读平台配置要走 `host.docker.internal`（容器里的 `127.0.0.1:4125` 是它自己），`ZEBRA_INTERNAL_TOKEN` 必须写进 `deploy/.env`——compose 读该目录 `.env`，不读 `stack.env`；没注入时不报错，只会永远用默认值。

## 📚 知识库（RAG）

小马能查平台自己的 SOP / 故障复盘，而不是靠模型记忆编：

```ts
rag_query(question: "重启服务的步骤是什么", collection_ids?: number[], top_k?: number)
// → { ok, answer, sources: [{doc_id, title, collection_id, chunk_index, score}], query_id }
```

### 全链路（全部实测）

![入库链路](docs/diagrams/rag/d1-ingest.png)

*入库：结构切片 → 与库内块比对 → 只嵌变化的部分 → 写 chunks + 存版本快照*

```text
上传 / 新建 → process（幂等切片，StructureChunker）
  → 真 embedding（text-embedding-v4，1536 维，显式传 dimensions）
  → 混合检索：向量（pgvector 余弦）+ 关键词（pg_trgm）→ 加权 RRF
  → rerank（gte-rerank-v2，cross-encoder；失败自动退回融合顺序）
  → 阈值过滤（MIN_SCORE=0.45）→ MD5 去重
  → 《标题》+[n] 组上下文 → glm-5.2 生成（要求标 [n]）
  → 流式 / 非流式两条出口
```

![检索链路](docs/diagrams/rag/d2-retrieval.png)

*检索：向量 + 关键词两路召回 → 加权 RRF → rerank → 阈值 0.45*

| 环节 | 关键决定 |
|---|---|
| 切片 | **按结构切不按字符切**：保留 Markdown 标题层级 / 代码块 / 表格，块前带 `heading_path`（`重启服务 SOP > 执行步骤`） |
| 增量索引 | 按 `content` 精确匹配复用已有块，只嵌变化的。实测改一节 4 块 → 复用 3 / 新嵌 1；回滚后 3 块全复用 |
| 版本 | 每次写入存全量快照（表 `document_versions`），按 `rag.version_keep` 保留最近版本，可看可回滚；**首次改动前补 `backfill` 快照** |
| 草稿隔离 | 已结案 Incident 或审计 Trace 可一键沉淀 `status="draft"` 复盘草稿至 RAG；**在线检索自动过滤 `draft` 与 `archived`**，人工审核发布为 `published` 后才进入小马问答召回 |
| 阈值 | 0.45。价值不是提拒答率（GLM-5.2 自己会拒答），而是**省一次模型调用 + 不依赖模型自觉 + 给出可解释理由** |
| 排序确定性 | `order_by(distance, chunk_id)`；否则同距离行顺序由 PG 决定，任何「A 比 B 好」的结论都可能是噪声 |
| 嵌入失败 | **绝不零向量兜底** —— 必须冒泡，否则「文档录进去了搜不到」且不报错 |

### 评测（64 用例 / 23 篇语料）

`python deploy/scripts/kb_corpus.py` 灌语料，`python deploy/scripts/kb-eval.py --run` 跑评测。
指标：Recall@5 / MRR@5 / 拒答准确率 / 误拒率 / 引用率。**拒答判定只看答案开头 120 字**（模型常先声明「没有资料」再补相邻内容）。

| 配置 | Recall@5 | MRR@5 | 拒答 | 误拒 | 引用 |
|---|---|---|---|---|---|
| 纯向量 | 98.0% | 0.913 | 100% | 6.0% | 94.0% |
| 混合检索（RRF） | 100% | 0.922 | 100% | 0% | 100% |
| **+ rerank** | **100%** | **0.967** | 100% | 0% | 100% |
| + MMR（默认关） | 98.0% | 0.957 | 100% | 0% | 100% |

**MMR 为什么默认关**：它确实让 top5 覆盖文档数 2.42→2.75，但把「服务发版之后出问题怎么退回上一版？」的目标文档挤出了 top5（Recall −2pp、MRR −0.01）。检索质量优先，需要多样化上下文时按请求传 `mmr=true`。

![部署与依赖](docs/diagrams/rag/d4-deployment.png)

*部署：RAG 是 4124 独立进程，网关 4121 走 `/rag` 反代；模型全走百炼，配置从 platform_config 30 秒热拉*

> 四张图（`d1-ingest` / `d2-retrieval` / `d3-generation` / `d4-deployment`，本文嵌入其中三张）的源文件在 `docs/diagrams/rag/`（SeeCode JSON），节点到代码的对应表见 [`docs/RAG-ARCHITECTURE.md`](docs/RAG-ARCHITECTURE.md)。

### 接口（ZebraRAG 共 28 条 `/api` 业务接口）

```text
GET / POST / PUT / DELETE  /api/collections · /api/collections/{id}
GET / POST / PUT / DELETE  /api/documents · /api/documents/{id} · /api/documents/{id}/chunks
POST /api/documents/upload · /api/documents/upload-zip · /api/documents/{id}/process
GET  /api/documents/{id}/versions · /versions/{n}
POST /api/documents/{id}/versions/{n}/restore
POST /api/query · /api/query/stream     # 一次性问答 / SSE 流式问答（sources → delta×N → done）
GET  /api/search · /api/queries         # 召回调试（只检索不调 LLM）与问答审计历史
```

（另含 `/`、`/health`、`/api/health`、`/metrics` 等探活与指标端点。）

> 前端**不能用 axios 读流**（它不做流式读取），必须 `fetch + ReadableStream` 手工解 SSE。

## ⚙️ 平台配置中心（`/settings`）

散在各微服务里的控制开关统一到 `platform_config`（**35 项 / 7 组**），默认 **30 秒热生效**（标 `restart_required=true` 的项需重启对应服务）。

| 分组 | 项数 | 配置项 | 消费者 |
|---|---|---|---|
| 模型与向量 | 9 | `rag.llm.endpoint` / `model` / `api_key`（只写不读）、`rag.embedding.{api_base,model,dim}`、`rag.rerank.model`、`feature.agent.{daily_budget_yuan,monthly_budget_yuan}` | RAG、小马、计费守卫 |
| 检索与答案 | 6 | `rag.rerank.enabled` / `rag.min_score` / `rag.top_k` / `rag.llm.{temperature,max_tokens}` / `rag.rate_limit.query_per_min` | RAG |
| 入库与切片 | 6 | `rag.chunk_size` / `chunk_overlap` / `rag.upload.{max_mb,max_zip_entries}` / `rag.version_keep` / `rag.rate_limit.ingest_per_hour` | RAG |
| 发布策略 | 5 | `cicd.deploy.max_batch_size`、`cicd.approval.timeout_minutes`、`cicd.task.stale_timeout_minutes`、`cicd.deploy.{watch_window_minutes,watch_auto_approval}` | CICD、发布观察窗守卫 |
| 通知 | 3 | `cicd.notify.feishu_webhook` / `feishu_secret`（只写不读）/ `on_finish` | CICD |
| 权限与会话 | 2 | `rbac.password.min_length` / `rbac.access_token_expire_minutes` | RBAC |
| 功能开关 | 4 | `feature.agent.write_enabled` / `feature.agent.budget_exceed_readonly` / `feature.deploy.auto_rollback_default` / `feature.rag.enabled` | 小马、CICD、RAG |

分层口径（**不是所有配置都该进页面**）：

| 层 | 存在哪 | 例子 | 能否页面改 |
|---|---|---|---|
| L0 启动参数 | `stack.env` / `deploy/.env` | PG 地址、端口 | 否 |
| L1 平台开关 | `platform_config` | 阈值、批量上限、版本保留数、功能开关 | ✅ 30s 热生效 |
| L2 资源级 | 业务表 + 资源级授权 | 某应用的部署配置 | 走各自页面 |
| L3 密钥 | 指针 + 加密存储 | 模型 key、飞书签名密钥、PAT | 只写不读 |

`deploy/scripts/check-settings-keys.py` 做**双向**校验：「库里有行但没人读」「代码读了但库里没行」都会失败。

## 🧰 工具面（72 个 MCP 工具：67 契约生成 + 4 控制面 + 1 知识库）

| 来源 | 数量 | 说明 |
|---|---|---|
| 契约自动生成 | 67 | 由 `contracts/routes_actual.yaml`（367 条业务路由：`cicd 177 / rbac 93 / alert 63 / gateway 17 / job 17`，排除 29 条后暴露 338 个动作）生成，覆盖 `cicd(32) / alert(15) / rbac(13) / job(6) / gateway(1)`，走网关，受 RBAC 约束 |
| 控制面手工登记 | 4 | `incident_list` / `incident_open` / `incident_advance` / `approval_list`（`control_tools.py`） |
| 知识库问答工具 | 1 | `rag_query`（`knowledge_tools.py`，经网关 `/rag/query` 带发起人 JWT 检索） |
| 外部 MCP | 动态 | 登记并启用后通过常驻会话按 `mcp_<server>__<tool>` 前缀挂载 |

67 个契约工具按风险上限（`risk_max`）分布：**21 个纯只读（`read`）**、**12 个含写动作（`write`）**、**34 个含高危动作（`destructive`）**；展开共 **338 个动作**（`read 159 / write 131 / destructive 48`）。

**边界**：任何人工审批决定端点（`/approve`、`/reject`、`/decide`，以及 `approval_decide`）在契约生成阶段全局硬排除（审批必须人工）；只读模式下按动作风险直接从各工具的 `action` 枚举中裁掉写 / 高危动作（无可读动作时才隐藏整个工具，此时暴露 65 个契约工具 / 70 个 MCP 工具）；destructive 动作即使在写模式下也不下发给模型；`feature.agent.write_enabled=false`（或预算超限触发 `budget_exceed_readonly`）时全局强制裁到只读。

## 🔁 改了接口之后：工具目录要跟着更新

小马 / MCP 能调什么，由 `tools/catalog.yaml` 决定，而它是从**契约快照**生成的。
后端加了接口但没走这三步，模型就永远看不到它：

```bash
# 第一个参数为包含 ZebraRBAC / ZebraCICD / ZebraRAG 等仓库的父目录（如 ../zebraops）
python scripts/extract_routes.py <zebraops_root> contracts/routes_actual.yaml
python tools/gen_catalog.py                     # 生成 tools/catalog.yaml
curl -X POST localhost:4126/assistant/capabilities/sync -H "Authorization: Bearer ***"
```

三条规则：

1. **分组按资源走**：`cicd:k8s` 这种粗前缀会把几十个动作塞进一个工具；`gen_catalog.py` 对 K8s 路径额外按 `/clusters/{id}/<sub>` 拆成 `cicd_k8s_pods` / `cicd_k8s_workloads` / `cicd_k8s_cluster` 等 15 个精细子工具。
2. **模型用不了或不该调的接口不要暴露**：`/terminal`（WebSocket）、`/download`（tar 流）、`/upload`（multipart）、登录/内部端点以及所有 `/approve`、`/reject`、`/decide` 人工审批端点共 29 条在抽取/生成规则中排除。
3. **同步会清理过期工具**：改分组后旧工具行自动清理，避免模型同时看到新旧两套。

## 🔐 权限（四道门 + 默认拒绝）

| 层 | 在哪 | 管什么 |
|---|---|---|
| 功能点 | `functions` 表 + 网关 | 这个接口能不能调（无权限**不渲染按钮**，不是置灰） |
| 项目级 | `role_repos` / `user_grants` | 角色或用户能看见哪些项目（应用只看自己名下） |
| 知识库集合级 | `role_collections` | 能检索哪些集合（文档 / 检索 / 问答都要过） |
| 能力层 | `/agent/capabilities` | 模型**能看见**哪些工具 / 技能，并支持**四层权限与爆炸半径透视**（`GET /assistant/capabilities/blast-radius` 按用户/角色模拟 UI 菜单、数据范围、AI 只读面与写操作爆炸半径） |

四层都过才执行。权限为空 = 看不到任何项目 / 集合（**默认拒绝**，与常见 PaaS 相反，有意为之）。
网关授权缓存 TTL 300 秒：改角色 / 项目 / 功能点后要么等 TTL 过期，要么触发内部刷新 / 重启网关。

## ✅ 写操作验证与自治闭环

`tools/catalog.yaml` 共有 **67 个契约工具 / 338 个动作**（`159 read / 131 write / 48 destructive`，即 **179 个非只读动作**）。
生成器基线覆盖全部 179 个写操作：**149 条验证规则**（**`strong 112 / medium 15 / weak 22`**）+ **30 条明确不可验证** = 179（**未覆盖 0**）。

运行时加载三份规则文件，按优先级合并去重后共 **154 条有效规则**（其余无规则动作均在明确不可验证白名单内）：

| 文件 | 条数 | 来源 |
|---|---|---|
| `tools/verify_rules.yaml` | 81（77 个独立动作） | 手写（关键路径，断言最具体，优先级最高） |
| `tools/verify_rules.auto.yaml` | 18 | 按创建类接口的返回 `id` 自动回查 |
| `tools/verify_rules.generated.yaml` | 149 | `gen_verify_all.py` 按路径形状全量生成（`strong 112 / medium 15 / weak 22`） |

`tests/test_verify_coverage.py` 守住七条硬断言（含 `weak <= 25` 永久质量门禁）：

| 测试 | 守什么 |
|---|---|
| `test_every_write_action_is_covered` | 每个非只读动作要么有规则，要么明确标注「不可验证」 |
| `test_unverifiable_has_reason` | 标「不可验证」必须写明原因（如 `cicd_servers.exec`、`cicd_k8s_cluster.connect`、`cicd_linux_machines.connect`） |
| `test_strong_rules_assert_something_concrete` | strong / medium 规则必须含具体字段断言，不能只判 200 |
| `test_generated_rules_dry_check` | 生成规则不许引用不存在的 `tool/action` |
| `test_no_rule_points_at_missing_action` | 三文件合并后不允许出现指向已改名/删除动作的悬空规则 |
| `test_rule_then_action_exists` | 规则的 `then` 回查动作必须真实存在于 catalog |
| `test_weak_rules_bounded_at_25` | `weak` 规则总数不得超过 25 条（当前 22 条），且每条必须写明原因 `note` |

没写规则的动作会出现在 `v_unverified_writes` 视图里 —— **宁可让它显眼，也不要假装验证过了**。

在此基础上，控制面（`agent_api`）串起五条跨服务运维闭环：

- **告警一键升级排障事件与自动回退**：`POST /api/incidents/from-alert` 将 `ZebraAlert` 告警或聚合事件升级为 AI 状态机 `Incident`；人工拒绝审批时自动将 `awaiting_approval` 回退至 `plan` 重做方案。
- **发布后观察窗守卫（`deploy_guard.py`）**：非回滚发布成功后自动进入观察窗（默认 `10` 分钟），期间若关联服务出现未静默 P0/P1 告警，自动比对 `deploy_release_snapshots` YAML diff 并拉起 `cicd_deploys.create_rollback` 人工回滚审批单。
- **动态服务拓扑（`topology.py`）**：`GET /api/topology` 支持 `业务服务`（自动发现 CICD 应用、kind 工作负载、网关路由、探针与近 6h 发布/活跃告警叠加）、`本地全栈`（18 个本机核心与监控组件实时探活）、`网络架构`、`发布链路` 四视图，供控制台交互式流光拓扑与 `ZebraAlert` 影响面关联消费。
- **标准预案资产包与无副作用干跑演练（`asset_pack.py`）**：`POST /api/playbooks/seed-pack` 幂等灌入 **20 套标准预案**（`ZebraAlert` 规则 + `ZebraJob` 多步编排）并同步 **11 项排障技能**；`POST /api/playbooks/{id}/drill` 在沙盒中实测只读 `GET` 步骤、拦截写请求与审批闸门，演练记录落库 `alert_playbook_runs`（`drilled` / `drill_failed`）。
- **结案复盘飞轮（`postmortem.py`）**：`POST /api/incidents/{id}/postmortem` 与 `POST /api/audit/traces/{trace_id}/postmortem` 自动提取时间线与工具证据写入 `ZebraRAG` `draft` 文档，人工审核发布后反哺 `rag_query`。

## 🩺 自检

```bash
python deploy/scripts/check-all.py --fast     # 11 项，约 20 秒
python deploy/scripts/check-all.py            # 加单测与界面断言
python deploy/scripts/check-all.py --publish  # 额外真跑「发布→回滚」（约 1 分钟）
python deploy/scripts/agent-eval.py --run     # 30 用例 Agent 行为基准评测（只读诊断/RAG/写 dry-run/安全拒止）

# 每日自检（cron 用的也是这一条链路）：
python deploy/scripts/daily-check.py          # = check-all --e2e + 活环境验证 + 写操作对账
```

三个口径注意：

- **`daily-check.py` 先加载 `deploy/local/stack.env` 再加载 `secrets.env`**——缺前者，写操作对账会连默认 5432（本机 PG 在 15432）报「PG 不可用」。
- **前端类型检查准绳是 `npx tsc -b`**，不是 `tsc --noEmit`（后者会漏类型错误）。
- **用户名单 500 会连坐三个自检项**——排查先看 `GET /rbac/users` 是否 200。

| 检查项 | 守什么 |
|---|---|
| 系统地图一致性 | `docs/SYSTEM-MAP.md` 与代码 / 接口不漂移 |
| 组件清单登记 | 新组件必须登记 |
| antd 间距 | 禁止在 antd 组件上用 Tailwind `mb-*` / `mt-*` |
| 前端 tsc | `tsc -b`（不是 `--noEmit`，后者不报的类型错误它报） |
| 配置项一致性 | `platform_config` ↔ 代码读取处 双向校验 |
| 表格用法 | 统一 `ZProTable` 用法 |
| 权限矩阵 | 每个接口的功能点权限断言 |

## 📈 监控（可观测性）

方案见 `docs/MONITORING-PLAN.md`，落地在 `deploy/monitoring/`（VictoriaMetrics + Grafana
+ vmalert → ZebraAlert）。各平台服务的 `/metrics` 由 VM 内置 promscrape 抓取，告警统一走
ZebraAlert 的 `/alert/api/ingest/alertmanager`，**不装第二套告警路由**。

- 启动：`docker compose -p zebramon -f deploy/monitoring/docker-compose.monitoring.yml --env-file deploy/.env up -d`
  + 宿主机原生 `windows_exporter`（127.0.0.1:9182）
- 面板：<http://127.0.0.1:3000>（`admin` / `GF_PASSWORD`，默认 demo 口令）
- 规则：17 条告警 + 3 条 SLO recording；详情见 `deploy/monitoring/README.md`

## 🧪 测试

```bash
# 从仓库根启动（127 个用例）
python -m pytest tests -q
```

覆盖：能力裁剪、写入原子性（两阶段记账 + `v_orphan_writes` 对账）、验证规则覆盖、记忆软删 / 恢复、会话归属、标题生成拒绝「答案当标题」、事件状态机迁移等。

其他仓库的测试：

| 仓库 | 用例 | 说明 |
|---|---|---|
| ZebraRBAC | 122 个测试函数（8 个测试文件） | 建独立的 `zebra_rbac_test` 库 |
| ZebraRAG | 118 passed | 建 `zebra_rag_test` 库 + 确定性替身向量（`PG_SERVER=127.0.0.1:15432`） |
| ZebraGateway | 90 个 `Test*` 函数（17 个文件 / 11 个包） | 测试内自注册假 sql 驱动 |
| ZebraCICD | 175 个 `Test*` 函数（50 个文件 / 9 个包） | DryRun + 必失败连接，不碰真集群 |
| ZebraAlert | 74 passed（离线单测）+ 21 项活栈验收 | 归一、去重、抑制、值班、升级、事件聚合与 CloudEvents |
| ZebraJob | 35 passed | cron 解析、风险定档、审批路由、并发组与瞬时错误重试 |

## 🛠️ 常用命令

```bash
python scripts/extract_routes.py <zebraops_root> contracts/routes_actual.yaml # 重新抽取路由契约（源码改了就跑）
python contracts/check_contracts.py                              # 校验契约：漂移、缺权限点、风险冲突
python tools/gen_catalog.py                                      # 生成 tools/catalog.yaml
python tools/gen_verify_all.py                                   # 按路径形状生成验证规则（--check 校验覆盖）
python tools/introspect_lists.py                                 # 对真实接口探字段（不猜字段名）
python mcp_server/smoke_test.py                                  # MCP 协议 + 真实工具调用自测
python mcp_server/rag_tool_check.py                              # 只验 rag_query 一个工具

python deploy/scripts/rebuild-embeddings.py                      # 换 embedding 模型后全量重建（默认 dry-run，--apply 执行）
python deploy/scripts/kb_corpus.py                              # 灌评测语料（可重复执行）
python deploy/scripts/kb-eval.py --run                          # 跑 RAG 评测（64 用例）
python deploy/scripts/agent-eval.py --run                       # 跑小马 Agent 行为基准评测（30 用例）
python deploy/scripts/seed-playbooks-and-skills.py              # 幂等灌入 20 套标准预案与 11 项排障技能
python deploy/scripts/check-settings-keys.py                    # 配置项双向一致性校验
```

## 🔌 外部 MCP 服务器

`/agent/mcp` 页面登记 → 探测工具 → 启用，之后它的工具会进入小马的可用工具集：

- **常驻会话**：一个后台事件循环 + 每个服务器一个长连（stdio / http），不做「每次调用 spawn 一个进程」；
- **工具清单缓存 60 秒**，避免每轮对话都 `list_tools`；
- **名字前缀** `mcp_<server>__<tool>`，与平台原生工具同名时跳过、不覆盖；
- **失败即标死**，下次调用重建会话。

实测接入第三方 `@modelcontextprotocol/server-filesystem`（stdio）：探测 14 个工具，调用 `mcp_fs-ext__list_directory` 正常返回目录树。

## 💰 模型、主备容灾与全渠道计费

- 模型配置在 `/agent/models`（DB 存 Fernet 密文，GET 只返回掩码，key 只写不读），支持绑定**备选降级模型（`fallback_model_id`）**：主模型遇 `429` / `5xx` / 超时自动单次切换备选模型并标记降级审计。
- 计费按**缓存命中 / 未命中 / 输出**三段计价 + 峰谷半价，实测 4218 prompt（3968 命中 / 250 未命中 / 85 输出）≈ ¥0.0013，比全按未命中省 6.6 倍。
- **全渠道统一账单与预算熔断（`assistant/billing.py`）**：统一汇总 `zebra_cicd.agent_llm_call`（小马同步与 `include_usage` 流式调用）及 `zebra_rag.query_history`（知识库同步与流式问答），支持日/月预算阈值（超限向 `ZebraAlert` 推送 `ModelBudgetExceeded` 告警，并在开启 `feature.agent.budget_exceed_readonly` 时自动将 AI 降级为只读模式）。
- RAG 与小马**共用同一把百炼 key**（地址归一化去掉 `/v1` 后相等才统一读 `platform_config`；不同源如 DeepSeek 仍用自己的）。

## 📌 已知限制

- **destructive 动作不暴露给模型**：写模式只放开 `read` / `write`。
- **写-记账不是数据库事务**：已做两阶段 + 对账视图，中断窗口内仍可能「值改了、结果没补」。
- **换 embedding 模型要全量重建**：现在有 409 拦截 + `/health` 一致性检查，但重建期间检索不可信；换不同维度还要改 `vector(N)` 列。
- **MMR 默认关闭**：开了会掉 Recall（100%→98%），见评测表。
- **权限缓存 300 秒**：改权限后最长一个 TTL 才全部生效。
- **平台级资源不做项目隔离**：模板、环境、K8s 集群、Git 服务器、镜像仓库、审计日志全局可见（取决于功能点）。
- **生成器基线 149 条验证规则中仍保留 22 条 weak**（`strong 112 / medium 15 / weak 22`，由单测硬限制 `<= 25` 且逐条注明客观原因）：主要是无持久副作用的即时连通性测试或一次性触发接口。
- **Agent 评测集（`agent-eval.py` 30 用例）默认基于确定性桩回归**：真实商业模型在超长多轮会话下的长尾分布仍需结合线上 `agent_tool_call` 持续观测。
- **CI 覆盖边界**：门面与演示栈仓（`zebraops` / `zebra-demo`）的 GitHub Actions CI 做静态与编排自检，本仓通过 `deploy/scripts/ci-local.sh` 与 pre-push 钩子跑无需活栈的单测与契约检查；完整写操作 / RAG / 小马链路仍靠本地 `check-all.py` / `daily-check.py` 或演示栈 `demo/verify.sh`（13 段断言）验证。
- **本地模型桩不是真模型**：向量是词袋哈希，答案是把检索内容摘出来，只用来验证链路。

更多逐条缺陷见 [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md)。

## 🔑 凭据

`.env` / `deploy/local/stack.env` 不入库，仓库只保留 `*.example` 模板。任何 token、口令、模型 key 一律不得提交；读配置时只显示掩码尾号。

## 🔗 相关仓库

GitHub [`ZebraOps`](https://github.com/ZebraOps) 组织（全部 11 个公开仓库，Apache-2.0）：

| 仓库 | 角色 |
|---|---|
| [zebraops](https://github.com/ZebraOps/zebraops) | 项目门面、平台总文档与同步演示栈 |
| [zebra-demo](https://github.com/ZebraOps/zebra-demo) | 一键演示栈源仓（13 容器编排 / 种子 / 13 段验收） |
| [zebra-admin](https://github.com/ZebraOps/zebra-admin) | 前端管理控制台 |
| [zebra-gateway](https://github.com/ZebraOps/zebra-gateway) | API 网关（鉴权 + 动态路由 + 反代） |
| [zebra-rbac](https://github.com/ZebraOps/zebra-rbac) | 身份与权限中心 |
| [zebra-cicd](https://github.com/ZebraOps/zebra-cicd) | 发布中心与 K8s 基础设施 |
| [zebra-rag](https://github.com/ZebraOps/zebra-rag) | 知识库与检索增强 |
| [zebra-agent](https://github.com/ZebraOps/zebra-agent) | AI 层：控制面、MCP 工具面、小马助手（本仓库） |
| [zebra-alert](https://github.com/ZebraOps/zebra-alert) | 告警接入、降噪、值班与事件聚合 |
| [zebra-job](https://github.com/ZebraOps/zebra-job) | 调度内核、多步编排与多人审批 |
| [zebra-web](https://github.com/ZebraOps/zebra-web) | 对外官网与系统文档（Cloudflare Workers 静态多页） |

## 📄 License

[Apache-2.0](./LICENSE)，署名见 [NOTICE](./NOTICE)。
