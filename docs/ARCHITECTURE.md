# ZebraOps 平台架构

> 最后核对：2026-12 ｜ 所有数字来自本机实测，不是估算。

## 1. 一句话

一套「经典微服务 + RBAC」的运维平台，外面加了一层**受治理的工具面**，让 AI 能在人的授权范围内动手，而不是只能聊天。

## 2. 服务清单

全平台共 **8 个平台服务**（`ZebraAdmin` 控制台 + `ZebraGateway` 网关 + 6 个后端服务 `RBAC / CICD / RAG / Agent / Alert / Job`；其中 `ZebraAgent` 运行 `:4125 agent_api` 与 `:4126 xiaoma` 两进程，进程口径为 9）+ 5 个基础设施组件：

| 服务 | 端口 | 技术栈 | 职责 | 本地运行方式 |
|---|---|---|---|---|
| ZebraAdmin | 4120 | React 19 + Vite + antd 5 | 唯一前端；7 个一级菜单组（61 个菜单项）/ 69 条前端路由 | Vite dev / nginx |
| ZebraGateway | 4121 | Go / Gin | 唯一入口：JWT 校验 → 权限判定 → 反代 | Docker |
| ZebraRBAC | 4122 | FastAPI + SQLAlchemy 2.0 + Alembic | 身份与权限判定中心 | 本机 venv + uvicorn |
| ZebraCICD | 4123 | Go / Gin + Jenkins + K8s client | 发布、K8s 操作、机器管理 | Docker |
| ZebraRAG | 4124 | FastAPI + pgvector | 文档入库与检索问答（28 条业务接口） | 本机 venv + uvicorn |
| ZebraAgent 控制面 | 4125 | FastAPI | incident / approval / 写入对账 / resume / `platform_config`（30 项） | 本机 venv + uvicorn |
| 小马 assistant | 4126 | FastAPI + SSE | 对话 runtime：loop / 工具 / 记忆 / 计费 / 外部 MCP 常驻会话 | 本机 venv + uvicorn |
| ZebraAlert | 4127 | FastAPI + Alembic | 告警接入 / 归一化 / 降噪抑制 / 值班 / 事件聚合 / 预案点火 | 本机 venv + uvicorn |
| ZebraJob | 4128 | FastAPI + Alembic | 薄调度内核：cron / 多步编排（含并发组）/ 风险定档多人审批 / 重试 | 本机 venv + uvicorn |
| PostgreSQL 16 | 15432（容器内 5432） | PG 16 + pgvector | 6 个业务库 + 默认 `postgres` 库（共 7 库）+ 全部审计表 | Docker |
| Redis | 6379 | Redis 7 | CICD 异步任务队列与缓存 | Docker |
| Jenkins | 9080 | LTS（自建镜像） | 流水线执行 | Docker |
| registry | 5000 | registry:2 | 镜像仓库 | Docker |
| kind 集群 | — | kind `zebra` | K8s 演练环境 | 本地容器 |

## 3. 请求链路

```text
浏览器
  │  HTTPS（Cloudflare Tunnel）/ HTTP
  ▼
ZebraAdmin :4120  ──fetch──▶  ZebraGateway :4121
                                   │  1. 验 JWT
                                   │  2. method + uri → RBAC 判定（缓存 CacheTTL 秒）
                                   │  3. 反代
        ┌───────────┬───────────┬──┴────────┬───────────┬───────────┐
        ▼           ▼           ▼           ▼           ▼           ▼
    ZebraRBAC   ZebraCICD   ZebraRAG   ZebraAgent  ZebraAlert   ZebraJob
      :4122       :4123       :4124       :4125       :4127       :4128
        └───────────┴───────────┴─────┬─────┴───────────┴───────────┘
                                      ▼
                         PostgreSQL 16 :15432 (5432)
```

小马是另一条链路，但**终点相同**：

```text
小马 :4126 ──MCP(stdio)──▶ MCP server（46 契约工具 + 4 控制面 + 1 rag_query = 51）
           ──HTTP + on-behalf-of JWT──▶ Gateway :4121
```

这条链路的关键点：小马**没有数据库连接、没有 K8s 客户端**。它唯一能做的事，就是调一个登记过的工具；而每个工具调用的权限，等于**发起人**的权限。

## 4. 数据分层（6 个业务库）

| 库 | 内容 |
|---|---|
| `zebra_rbac` | 用户、组、角色、权限点、菜单、组织、岗位 |
| `zebra_gateway` | 动态路由表、白名单、访问日志 |
| `zebra_cicd` | 仓库、应用、环境、模板、部署记录、生产审批（`deploy_approvals`）、K8s 集群、机器 |
| `zebra_rag` | 文档、chunk、embedding（pgvector 1536 维）、检索历史 |
| `zebra_alert` | 告警源、告警实例、事件时间线、推送记录、静默、主动探针、通道/路由/值班表、预案绑定 |
| `zebra_job` | 任务定义、执行历史（`job_runs`）、选主租约（`job_locks`）、审批单与业务域审批路由 |
| `zebra_cicd`（AI 控制面表） | `agent_trace` / `agent_tool_call` / `agent_approval` / `agent_incident` / `agent_incident_event` / `agent_session` / `agent_message` / `agent_tool` / `agent_skill` / `agent_skill_use` / `agent_capability_binding` / `agent_memory` / `agent_model` / `agent_llm_call` / `agent_mcp_server` / `platform_config` |

AI 控制面与审计表放在 `zebra_cicd` 而不是单开库，是因为 `agent_tool_call` 要频繁 JOIN 发布记录，跨库做不到。

## 5. 契约层

平台的 **287 条业务路由**不是手写清单，是从源码自动抽出来的：

| 项 | 数值 | 来源 |
|---|---|---|
| 路由总数 | 287（`rbac 93 / cicd 177 / gateway 17`） | `scripts/extract_routes.py` 扫源码 → `contracts/routes_actual.yaml` |
| 派生权限点 | 220 | 同上 |
| 排除路由 / 暴露动作 | 排除 17 条 → 暴露 **270 个动作**（`read 126 / write 107 / destructive 37`） | `tools/gen_catalog.py` |
| 权限冲突 | 0 | `contracts/check_contracts.py` |
| 契约工具数 | **46**（按 `risk_max`：`read 13 / write 8 / destructive 25`） | `tools/catalog.yaml`（MCP Server 另含 4 控制面 + 1 `rag_query` = **51**） |
| 非只读写操作 | **144**（`107 write + 37 destructive`） | 同上 |
| 生成器基线验证规则 | **126**（`strong 47 / medium 13 / weak 66`）+ **18 条明确不可验证** = 144（未覆盖 0） | `tools/gen_verify_all.py --check` |
| 运行时合并有效规则 | **131**（`verify_rules.yaml` 56 + `verify_rules.auto.yaml` 18 + `verify_rules.generated.yaml` 126 去重合并，仅 13 个动作无规则） | `mcp_server/zebra_mcp/registry.py` |

**287 → 46 是收敛，不是删减**：原先粗粒度的 K8s 路由按子资源拆分为 `cicd_k8s_pods`、`cicd_k8s_workloads`、`cicd_k8s_cluster` 等 15 个精细工具；单个工具通过 `action` 参数聚合同资源的增删改查。只读模式下直接将非 `read` 动作从各工具的 `action` 枚举中裁掉（而非粗暴隐藏整个工具）。

## 6. 为什么这样分层

| 决策 | 理由 |
|---|---|
| 授权放在 Gateway，不放各服务 | 一处判定，一处审计；服务端改动为零 |
| 工具面单独一层（MCP） | 模型看到的是语义动作（如 `cicd_k8s_workloads` 重启工作负载），不是 287 条散乱 URL |
| 审计写在调用链上（`trace_id`） | 事后能完整回放一次「模型为什么这么做」 |
| 审批走独立的控制面（4125） | 审批必须人做，不能是模型的一个工具 |
| 前端只连网关 | 没有服务直连，权限模型才成立 |

## 7. 当前部署与仓库形态

- **开源仓库**：GitHub `ZebraOps` 组织下 **11 个公开仓库**（Apache-2.0）。
- **对外官网**：`ZebraWeb`（4 个独立 HTML 多页入口）部署于 Cloudflare Workers 静态资源（`https://zops.org.cn`）。
- **一键演示栈**：`zebraops` / `zebra-demo` 提供 **13 个常驻容器 + 1 个一次性 `demo-seed`** 隔离环境（`bash demo/up.sh` + `demo/verify.sh` 13 段验收）。
- **本地开发与内网入口**：前端 `http://127.0.0.1:4120`，网关 `http://127.0.0.1:4121`，运维台经 Cloudflare Tunnel（`https://zebra.zops.org.cn`）受控访问。

生产化时要改的三件事：HTTPS 终止放边缘或网关、密钥进 KMS/Vault（不能留在 `.env`）、审计表按时间分区。
