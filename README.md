# ZebraAgent

ZebraOps 的 AI 层：**受治理的 MCP 工具面 + Incident 状态机 + 审计 + 运维助手「小马」**。

核心主张：不做「让模型直接操作生产」，而是先让 **工具可授权、动作可验证、决策可回放**，再谈自愈。

## 它解决什么问题

传统运维 AI 的两种失败方式：

1. **给模型一个超管账号** —— 它做对了没人知道，做错了没人拦得住。
2. **只做只读问答** —— 有用但有限，真正耗人的是「改配置、重启服务」这类写操作。

ZebraAgent 的做法是：模型只能通过**登记过的工具**动手，每个写操作都套 **dry-run → 人工审批 → 执行 → Verify → 可回滚**，每一步落 `trace_id` 审计；授权用**发起人**的权限（on-behalf-of JWT），模型永远不会比操作它的人权限更大。

## 在平台中的位置

```
              ┌──────────────────────────────┐
ZebraAdmin ──▶│ 小马 (assistant :4126)        │
  (Xiaoma      │  loop / context / tools       │
   Drawer)     └───────────┬──────────────────┘
                           │ MCP (stdio)
              ┌────────────▼──────────────────┐        ┌────────────────────┐
              │ MCP server (29 tools)         │◀──────▶│ 外部 MCP 服务器      │
              │ 读工具直连 / 写工具走审批       │ 常驻会话 │ stdio / http        │
              └────────────┬──────────────────┘        │ 工具名 mcp_<srv>__x │
                           │ on-behalf-of JWT          └────────────────────┘
              ┌────────────▼──────────────────┐
              │ ZebraGateway :4121            │──▶ RBAC / CICD / RAG
              └───────────────────────────────┘
                           │
              ┌────────────▼──────────────────┐
              │ agent_api :4125 (控制面)        │
              │ incident / approval / resume   │
              └───────────────────────────────┘
```

## 目录结构

```
ZebraAgent/
├── assistant/            # 小马 runtime：loop / context / tools / 会话 / 记忆 / 计费 / 能力
├── mcp_server/zebra_mcp/ # MCP 工具面：registry / store / approvals / rollback / catalog
│   ├── control_tools.py  #   控制面工具（事件 / 审批查询）
│   └── knowledge_tools.py#   知识库工具（rag_query）
├── agent_api/            # 控制面 HTTP：incident、approval、writes 对账、resume
├── contracts/            # 路由与权限契约（自动抽取 + 校验）
├── db/                   # 审计、能力、记忆、审批、事件等建表脚本
├── tools/                # catalog.yaml / verify_rules.yaml / rollback_rules.yaml + 生成器
│                         # + stub_model_server.py（本地 OpenAI 兼容桩，含向量接口）
├── eval/                 # 小马评测集
├── tests/                # pytest（97 用例）
├── skills/               # 技能示例（技能正文以 DB 为准）
└── deploy/               # compose、Dockerfile、本地 env 模板
```

## 五条地基约束（任何代码不得绕过）

1. **agent 不直连数据库、不直连 K8s** —— 一切动作必须是一次工具调用。
2. **授权在 Gateway** —— 工具调用带 on-behalf-of JWT，用**发起人**权限求交集。
3. **写操作必须 dry-run + 审批 + Verify + 回滚声明**，缺一项不给模型调用资格。
4. **每个决策落 trace 与审计**（`trace_id` 贯穿 plan → tool → result → verify）。
5. **审批必须人工** —— 没有 `approval_decide` 工具，否则等于自己批自己。

## 🔁 改了接口之后：工具目录要跟着更新

小马 / MCP 能调什么，完全由 `tools/catalog.yaml` 决定，而它是从**契约快照**生成的。
后端加了接口但没走这三步，模型就永远看不到它（表现为「让小马查 ConfigMap，它说没有这个能力」）：

```bash
python scripts/extract_routes.py F:/code/zebraops contracts/routes_actual.yaml
python tools/gen_catalog.py                     # 生成 catalog.yaml
curl -X POST localhost:4126/assistant/capabilities/sync -H "Authorization: Bearer <jwt>"
```

三条规则：

1. **分组按资源走**：`cicd:k8s` 这种粗前缀会把 35 个动作塞进一个工具，模型无法可靠选择；
   `gen_catalog.py` 里对 k8s 路径额外按 `/clusters/{id}/<sub>` 拆成 `cicd_k8s_pods` / `cicd_k8s_configmaps` 等。
2. **模型用不了的接口不要暴露**：`/terminal`（WebSocket）、`/download`（tar 流）、`/upload`（multipart）
   都在 `EXCLUDE_PATH_SUBSTR` 里排除。
3. **同步会清理过期工具**：改分组后旧工具行必须删掉，否则模型会同时看到新旧两套、选到不存在的路由。

写动作默认不下发：`ZEBRA_ALLOW_WRITE=1` 才开放，且仍走审批。

## 快速开始（本地全栈）

```bash
# 依赖：Docker Desktop、Python 3.11、kind（K8s 演练用）
cp deploy/.env.example deploy/.env      # 填 PG / JWT / 模型 key
docker compose -f deploy/docker-compose.infra.yml up -d      # PG + Redis + Jenkins + registry
docker compose -f deploy/docker-compose.services.yml up -d   # gateway / cicd

# 控制面
F:/code/.venv-mcp/Scripts/python.exe -m uvicorn agent_api.app:app --host 127.0.0.1 --port 4125
# 小马
F:/code/.venv-mcp/Scripts/python.exe -m assistant.api
```

> `agent_api` 必须**从仓库根**用 `-m uvicorn agent_api.app:app` 启动；在 `agent_api/` 目录里用 `app:app` 会报 `attempted relative import with no known parent package`。

健康检查：

```bash
curl -s http://127.0.0.1:4125/health
curl -s http://127.0.0.1:4126/health
```

## 工具面（29 个）

| 来源 | 数量 | 说明 |
|---|---|---|
| 业务工具 | 24 | 由 `contracts/` 抽出的路由生成，走网关，受 RBAC 约束 |
| 控制面工具 | 4 | `incident_list` / `incident_open` / `incident_advance` / `approval_list`，走 :4125，权限点前缀 `agent:` |
| 知识库工具 | 1 | `rag_query`，走网关 `/rag/query`（2026-11 新增） |
| 外部 MCP 工具 | 动态 | 登记后按 `mcp_<server>__<tool>` 前缀挂进来 |

**边界**：`approval_decide` 不存在（审批是人）；destructive 动作不暴露；控制面写工具不允许从外部 MCP 再挂一份绕过 `allow_write`。

## 知识库问答（RAG）

小马能查平台自己的 SOP / 故障复盘，而不是靠模型记忆编：

```ts
rag_query(question: "重启服务的步骤是什么", collection_ids?: number[], top_k?: number)
// → { ok, answer, sources: [{doc_id, title, collection_id, chunk_index}], query_id }
```

链路（全部实测）：

```
文档 POST /api/documents
  → 分块（TextChunker，重叠生效）
  → 嵌入（1536 维）
  → chunks 表
  → 检索（pgvector 余弦 + collection/doc_type 过滤）
  → 网关 /rag/query（service_routes: /rag → :4124, rewrite=/api）
  → rag_query 工具
```

接线时发现并修掉三个断点（原 KNOWN-ISSUES 未收录）：

| 问题 | 后果 |
|---|---|
| `process_document` 从未被任何 API 调用 | 文档「创建成功」但 chunks 永远 0 行，检索永远空 |
| `sources` 只有 `doc_id` | 出处无法点回去，现在带 `title` 和 `collection_id` |
| `LLM_API_ENDPOINT` 默认值拼错 | 默认 `…/coding/anthropic` + `/v1/chat/completions` → 必然 404 |

> 本地模型桩 `tools/stub_model_server.py` 提供 `/v1/embeddings`（1536 维词袋哈希、确定性）。
> 它只表达**字面重合**，够验证链路，**不能用来评估检索质量**。

## 外部 MCP 服务器

`/agent/mcp` 页面登记 → 探测工具 → 启用，之后它的工具会进入小马的可用工具集：

- **常驻会话**：一个后台事件循环 + 每个服务器一个长连（stdio / http），不做「每次调用 spawn 一个进程」；
- **工具清单缓存 60 秒**，避免每轮对话都 `list_tools`；
- **名字前缀** `mcp_<server>__<tool>`，与平台原生工具同名时跳过、不覆盖；
- **失败即标死**，下次调用重建会话。

实测接入第三方 `@modelcontextprotocol/server-filesystem`（stdio）：

```
探测: ok · 14 个工具
常驻会话工具数: 14
调用 mcp_fs-ext__list_directory → [FILE] AI-NATIVE.md … [DIR] superpowers
```

## 模型与计费

- 模型配置在 `/agent/models` 页面（DB 存 Fernet 密文，GET 只返回掩码，key 只写不读）。
- 计费按**缓存命中 / 未命中 / 输出**三段计价 + 峰谷半价，实测 4218 prompt（3968 命中 / 250 未命中 / 85 输出）≈ ¥0.0013，比全按未命中省 6.6 倍。

## 能力治理（两层）

| 层 | 在哪 | 管什么 |
|---|---|---|
| 能力层 | `/agent/capabilities` | 模型**能看见**哪些工具/技能（无绑定=全部只读；有绑定=白名单） |
| 权限层 | ZebraRBAC + Gateway | **能不能做成**（RBAC 权限点） |

两层都过才执行。

## 写操作验证

`tools/catalog.yaml` 登记 **97 个非只读动作**（65 write + 32 destructive），`tools/verify_rules.yaml` 里 **94 条规则**（2026-11-04 实测核过）：

| 强度 | 数量 | 含义 |
|---|---|---|
| strong | 34 | 断言具体字段值 |
| medium | 13 | 用返回 id 回查 |
| weak | 38 | 只证明接口通 |
| 未标强度 | 9 | 待补 |
| 不可验证 | 3 | `cicd_servers.exec`、`cicd_k8s.connect`、`cicd_linux_machines.connect`（已写明原因） |

`tests/test_verify_coverage.py` 守护：每条写操作必须有规则或明确标注不可验证，且 strong/medium 必须含具体断言。

## 测试

```bash
cd F:/code/ZebraAgent
F:/code/.venv-mcp/Scripts/python.exe -m pytest tests -q      # 97 passed
```

覆盖：能力裁剪、写入原子性（两阶段记账 + `v_orphan_writes` 对账）、验证规则覆盖、记忆软删/恢复、会话归属、标题生成拒绝「答案当标题」、事件状态机迁移等。

其他四个仓库的测试（2026-11 补）：

| 仓库 | 用例 | 说明 |
|---|---|---|
| ZebraRBAC | 93 passed（2 xfail） | 建独立的 `zebra_rbac_test` 库 |
| ZebraRAG | 75 passed | 建 `zebra_rag_test` 库 + 确定性替身向量 |
| ZebraGateway | 57 Test / 194 个用例（含子用例） | 测试内自注册假 sql 驱动 |
| ZebraCICD | 59 Test / 245 个用例（含子用例） | DryRun + 必失败连接，不碰真集群 |

## 常用命令

```bash
python tools/extract_routes.py     # 重新抽取路由契约（源码改了就跑）
python tools/check_contracts.py    # 校验契约：漂移、缺权限点、风险冲突
python tools/gen_verify_all.py     # 按路径形状生成验证规则
python tools/introspect_lists.py   # 对真实接口探字段（不猜字段名）
python mcp_server/smoke_test.py    # MCP 协议 + 真实工具调用自测
python mcp_server/rag_tool_check.py# 只验 rag_query 一个工具
```

## 最近更新（2026-11）

**9 条高危缺陷全部修复**（原先用 strict xfail 记录，修完即转绿）：

| 缺陷 | 现象 | 修法 |
|---|---|---|
| R1 `refresh-token` 恒 500 | 令牌过期后完全没有续期手段 | 用了不存在的 `settings.JWT_ALGORITHM`，改用模块常量 |
| R2 `/users/{id}/job` 恒 500 | 访问不存在的 `user.job` | 改为读 `user_jobs`，返回列表（**响应体由对象变数组**） |
| G5 跨知识库泄漏 | `doc_types` 没命中时过滤条件被丢弃 | 没命中直接返回空 |
| G1 分块重叠失效 | `overlap` 配置存在但从未生效 | 重叠生效 + 保证推进 + 收尾特判 |
| W1 路由前缀无边界 | `/rbacx/users` 被 `/rbac` 吃掉，转发到错误上游并返回 200 | 前缀必须落在路径分段边界 |
| C1/C2 镜像 tag 改写 | `registry:5000/zebra/api:1.0` → `registry:20241104` | 先剥 digest，只有最后一个 `/` 后的冒号才算 tag |
| C3 Jenkins 参数错位 | 描述拿到分支、`TARGET_BRANCH` 拿到仓库 URL | Sprintf 参数对位 + XML 文本转义 |
| C5 `envFrom` panic | 遇到 `secretRef` 直接 nil pointer | 按 configMapRef / secretRef 分支处理 |

新增能力：**RAG 接入工具面**（`rag_query`）、**外部 MCP 接入 runtime**（常驻会话 + 前缀消歧）。

**发布系统（CICD）单块做透**，能力清单见 [ZebraCICD/README](../ZebraCICD/README.md#-发布能力应用--环境驱动)，摘要：

| 能力 | 一句话 |
|---|---|
| 应用 × 环境驱动 | 发布参数由部署配置解析，缺项在提交前就阻断 |
| 就绪 + 健康检查 | Pod 真正就绪才算成功；状态码/响应体/请求头可配 |
| 改动记录 | 记下这次实际改了哪些资源（ConfigMap 的 key 差异、Service 端口、各资源 apply 结果） |
| 版本与回滚 | 可回滚到任意历史版本；可配「失败自动回滚」（默认关） |
| 取消 | 进行中任务可取消，`CANCELLED` 终态不会被覆盖 |
| 批量发布 | 同环境多应用串行，失败即停或继续 |
| 审计 | 发起人、状态迁移、部署配置变更（含快照）全部落库 |
| 更多资源类型 | StatefulSet / CronJob / Ingress 等走 dynamic client，未登记 kind 明确报错 |
运维侧：边缘入口收敛、Redis 加固（只绑回环 + 强制密码 + 禁 `CONFIG`，详见 ZebraOps 运维笔记）。

## 已知限制

- **destructive 动作不暴露给模型**：写模式只放开 read / write。
- **写-记账不是数据库事务**：已做两阶段 + 对账视图，中断窗口内仍可能「值改了、结果没补」。
- **38 条 weak + 9 条未标强度**：接口通了不等于结果对了。
- **真实模型行为分布缺评测**：多 tool_call、编造工具名、不按结果继续等仍缺统计。
- **本仓库无 CI**：另外五个仓库已有 `.gitlab-ci.yml`，ZebraAgent 还没加。
- **本地模型桩不是真模型**：向量是词袋哈希，答案是把检索内容摘出来，只用来验证链路。

## 凭据

`.env` / `deploy/local/stack.env` 不入库，仓库只保留 `*.example` 模板。任何 token、口令、模型 key 一律不得提交。

## 相关仓库

私有 GitLab（ZebraOps 组）：

| 仓库 | 角色 |
|---|---|
| [zebra-admin](https://gitlab.com/zebra-ops/zebra-admin) | 前端控制台 |
| [zebra-gateway](https://gitlab.com/zebra-ops/zebra-gateway) | 网关（鉴权 + 反代） |
| [zebra-rbac](https://gitlab.com/zebra-ops/zebra-rbac) | 身份与权限 |
| [zebra-cicd](https://gitlab.com/zebra-ops/zebra-cicd) | 发布 / K8s |
| [zebra-rag](https://gitlab.com/zebra-ops/zebra-rag) | 知识库 |
| [zebra-agent](https://gitlab.com/zebra-ops/zebra-agent) | 本仓库 |
