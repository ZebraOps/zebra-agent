# ZebraOps 平台架构

> 最后核对：2026-11-03 ｜ 所有数字来自本机实测，不是估算。

## 1. 一句话

一套"经典微服务 + RBAC"的运维平台，外面加了一层**受治理的工具面**，让 AI 能在人的授权范围内动手，而不是只能聊天。

## 2. 服务清单

| 服务 | 端口 | 技术栈 | 职责 | 运行方式 |
|---|---|---|---|---|
| ZebraAdmin | 4120 | React 19 + Vite + antd 5 | 唯一前端；业务页 + AI 页 + 小马入口 | Vite dev server |
| ZebraGateway | 4121 | Go / Gin | 唯一入口：JWT 校验 → 权限判定 → 反代 | Docker |
| ZebraRBAC | 4122 | FastAPI + SQLAlchemy 2.0 + Alembic | 身份与权限判定中心 | 本机 venv + uvicorn |
| ZebraCICD | 4123 | Go / Gin + Jenkins + K8s client | 发布、K8s 操作、机器管理 | Docker |
| ZebraRAG | 4124 | FastAPI + pgvector | 文档入库与检索问答 | 本机 venv + uvicorn |
| ZebraAgent 控制面 | 4125 | FastAPI | incident / approval / 写入对账 / resume | 本机 venv + uvicorn |
| 小马 assistant | 4126 | FastAPI + SSE | 对话 runtime：loop / 工具 / 记忆 / 计费 | 本机 venv + uvicorn |
| PostgreSQL | 5432 | PG 16 + pgvector | 四个库 + 全部审计表 | Docker |
| Jenkins | 9080 | LTS（自建镜像） | 流水线执行 | Docker |
| registry | 5000 | registry:2 | 镜像仓库 | Docker |
| kind 集群 | — | kind `zebra` | K8s 演练环境 | 本地容器 |

## 3. 请求链路

```
浏览器
  │  HTTPS（内网穿透）/ HTTP
  ▼
ZebraAdmin :4120  ──fetch──▶  ZebraGateway :4121
                                   │  1. 验 JWT
                                   │  2. method + uri → RBAC 判定（缓存 CacheTTL 秒）
                                   │  3. 反代
                    ┌──────────────┼───────────────┬──────────────┐
                    ▼              ▼               ▼              ▼
              ZebraRBAC :4122  ZebraCICD :4123  ZebraRAG :4124  ZebraAgent :4125
                    │              │               │              │
                    └──────────────┴───────┬───────┴──────────────┘
                                           ▼
                                   PostgreSQL :5432
```

小马是另一条链路，但**终点相同**：

```
小马 :4126 ──MCP(stdio)──▶ MCP server(28 tools) ──HTTP+on-behalf-of JWT──▶ Gateway :4121
```

这条链路的关键点：小马**没有数据库连接、没有 K8s 客户端**。它唯一能做的事，就是调一个登记过的工具；而每个工具调用的权限，等于**发起人**的权限。

## 4. 数据分层

| 库 | 内容 |
|---|---|
| `zebra_rbac` | 用户、组、角色、权限点、菜单、组织、岗位 |
| `zebra_gateway` | 动态路由表、白名单 |
| `zebra_cicd` | 仓库、应用、环境、模板、部署记录、K8s 集群、机器 |
| `zebra_rag` | 文档、chunk、embedding（pgvector） |
| `zebra_cicd`（AI 表） | `agent_trace` / `agent_tool_call` / `agent_approval` / `agent_incident` / `agent_incident_event` / `agent_session` / `agent_message` / `agent_tool` / `agent_skill` / `agent_skill_use` / `agent_capability_binding` / `agent_memory` / `agent_model` / `agent_llm_call` / `agent_mcp_server` |

审计表放在 `zebra_cicd` 而不是单开库，是因为 `agent_tool_call` 要频繁 JOIN 发布记录，跨库做不到。

## 5. 契约层

平台的 168 条路由不是手写清单，是从源码抽出来的：

| 项 | 数值 | 来源 |
|---|---|---|
| 路由总数 | 168（rbac 79 / cicd 77 / gateway 12） | `tools/extract_routes.py` 扫源码 |
| 派生权限点 | 155 | 同上 |
| destructive 接口 | 32 | 按 method + 路径动词判定 |
| 权限冲突 | 0 | `tools/check_contracts.py` |
| MCP 工具 | 28 | `mcp_server/zebra_mcp/catalog.yaml` |
| 写操作 | 95 | 同上 |
| 验证规则 | 92（strong 38 / medium 13 / weak 41） | `tools/verify_rules.yaml` |
| 明确不可验证 | 3 | exec / connect 类 |

**168 → 28 是收敛，不是删减**：一个 `cicd_k8s` 工具覆盖 list / get / pods / delete / restart 等 10 个动作，参数决定行为，风险上限决定它能不能被模型看见。

## 6. 为什么这样分层

| 决策 | 理由 |
|---|---|
| 授权放在 Gateway，不放各服务 | 一处判定，一处审计；服务端改动为零 |
| 工具面单独一层（MCP） | 模型看到的是语义动作（"重启服务"），不是 168 个 HTTP 接口 |
| 审计写在调用链上（trace_id） | 事后能完整回放一次"模型为什么这么做" |
| 审批走独立的控制面（4125） | 审批必须人做，不能是模型的一个工具 |
| 前端只连网关 | 没有服务直连，权限模型才成立 |

## 7. 当前部署形态

**全部本地跑通，线上未部署**。本地地址：

- 前端 `http://127.0.0.1:4120`
- 网关 `http://127.0.0.1:4121`
- 内网穿透域名 `https://zebra.zops.org.cn`（Cloudflare Tunnel，仅测试）

生产化时要改的三件事：HTTPS 终止、密钥托管（不能放 `.env`）、审计表分区。
