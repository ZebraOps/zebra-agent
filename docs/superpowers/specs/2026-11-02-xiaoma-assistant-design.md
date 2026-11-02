# 小马（Xiaoma）· 平台内置运维助手 设计文档

日期：2026-11-02
状态：**待大明确认**（确认后才进入实现计划）
路线：A —— 平台内自建 runtime（他于 2026-11-02 选定）

---

## 1. 意图与为什么

ZebraOps 现在已经是「AI 可操作的系统」：有统一网关鉴权、RBAC 权限点、28 个 MCP 工具、
事件状态机、审批 + Verify + 回滚 + 审计。但**系统本身没有模型**——所有判断来自外部
（Hermes 或人）。结果是：能力在，智能不在。

目标是把这三件事做进平台：

1. **AI Native 底座**：模型是可替换的配置项，不是写死的代码；
2. **全局运维助手「小马」**：任何页面随时召唤，能读真实数据、能提议动作；
3. **能力管理**：skill / MCP 工具 / 模型 都在平台里登记、授权、启停。

## 2. 目标 / 非目标 / 反目标

**目标**
- 换模型只改配置（provider + model + key），不改业务代码；
- 小马能回答「这个集群现在有什么 pod」「这条事件为什么卡在 plan」，**答案带真实数据出处**；
- 小马提议的写操作**必须**经现有审批流程，人批准才执行，执行后自动 Verify；
- skill 与 MCP 工具可在页面启停、绑定到角色；绑定变了，运行时立刻生效；
- 每次模型调用有 token / 成本 / 延迟记录，可按用户与天限额。

**非目标（本期不做）**
- 不做自动告警接入（没有告警源，等 Prometheus/Alertmanager 就绪）；
- 不做跨平台（飞书 / 手机）——但 runtime 保持 headless，后期只加薄适配层；
- 不做模型微调、不做本地 GPU 推理服务；
- 不做多租户隔离（单组织）。

**反目标（做成了也算失败）**
- 小马变成「能聊天但不能动真数据」的演示壳；
- 小马绕开审批直接改线上对象；
- 为了接模型，把 5 个上游服务拆开重写；
- 能力注册表只是好看，运行时仍把全部工具塞给模型。

## 3. 约束

- **复用现有鉴权**：JWT（HS256，与 RBAC/Gateway 同 secret）；权限点按 `(method, uri)` 校验，
  uri 支持 `{id}` 模板（已实测）。
- **小马的身份是「用户代理」**：实际权限 = 当前登录用户的权限 **∩** agent 身份上限，
  取交集后调网关；agent 不能因为自己是 agent 就获得更多。
- **写操作四件套不可省**：dry-run → 审批单 → 执行 → Verify（+ 回滚声明）。
- 凭据只进 `deploy/.env`，配置与代码里只留占位符；模型的 key 进库前加密。
- 本地优先：全部在 127.0.0.1 上跑通再谈上线。
- 单机内存有限（32G，已用 ~19G）：新增常驻进程 ≤ 2 个，单进程 RSS 目标 < 300MB。

## 4. 三条路线与选择

| 路线 | 做法 | 优点 | 致命缺点 |
|---|---|---|---|
| **A（选定）** | `agent_api` 扩成 assistant 服务，自写 tool-calling loop；工具走 MCP；模型走自建 ModelGateway | 复用全部治理面；单进程可控；审计天然打通 | loop 要自己写（1–2 周） |
| B | 把 Hermes 当 runtime，平台只做 UI | 三五天出 demo，能力最全 | 平台依赖外部进程；审计/审批打通成本高 |
| C | LangGraph / Pydantic AI 当 runtime | 状态与中断现成 | 与 incident 状态机概念重叠，两套状态机打架 |

选 A 的理由：统一鉴权面、执行面（资源已是对象）、审计面，这三样是别处买不到的资产，
A 让它们继续有效；B 和 C 都会把它们绕开。

## 5. 架构（五层）

```
5  入口层：ZebraAdmin 全局浮窗「小马」（SSE 流式）｜ 后期：飞书/CLI 薄适配
4  运行时：assistant 服务（FastAPI + SSE + tool-calling loop + 会话记忆 + 预算守卫）
3  能力层：MCP 工具面（权限点/风险/verify 声明）｜ Skill 包 ｜ RAG 检索
2  执行层：网关（JWT + RBAC 逐接口校验）→ RBAC / CICD / RAG / kind 集群
1  数据层：PG（会话·消息·审计·注册表）＋ 模型接入 ModelGateway（多 provider）
側  治理：trace_id 贯穿 调用→工具→结果→验证；审批 / Verify / 回滚 / 成本计量
```

**关键数据流（一次提问）**

```
浮窗提问 → POST /assistant/chat (SSE)
  → 组装上下文（页面上下文 + 会话历史 + 可用工具集[按绑定裁剪]）
  → ModelGateway.chat(model, messages, tools)
  → 模型返回 tool_call → 运行时执行 MCP 工具（带用户 JWT）
      → 网关按权限点校验 → 业务服务
      → 写 agent_tool_call（含 trace_id）
  → 工具结果回灌模型 → 继续或给出答案
  → SSE 推 chunk；写 agent_llm_call（token/成本/延迟）
```

**写操作的额外一跳**：模型只能产出 `approval_request`，运行时生成审批单，页面批准后
才允许执行；小马**没有** `/api/approvals/{id}/decide` 的权限（已有实现，实测 403）。

## 6. 技术选型

| 层 | 选型 | 为什么这样选 |
|---|---|---|
| 后端服务 | **Python 3.11 + FastAPI** | 复用现有 `agent_api`、`zebra_mcp`；上游 RAG 也是 Python |
| 流式 | **SSE**（`text/event-stream`） | 单向推送够用，比 WebSocket 少一层心跳与重连逻辑 |
| 模型接入 | **自研薄层 ModelGateway**（OpenAI 兼容协议） | DeepSeek / Qwen / vLLM / Ollama / 腾讯 lkeap 全兼容；300 行以内。后续要多 provider 负载均衡再套 LiteLLM，业务代码不用改 |
| 工具协议 | **MCP（官方 python sdk）** | 已有 `zebra_mcp` server；同一 registry 支持 stdio / streamable-http 两种传输 |
| 工具执行 | 运行时进程内调用 registry（不经 stdio 序列化） | 少一次进程边界，延迟低；stdio 保留给 Hermes |
| 存储 | **PostgreSQL 16**（已有）+ sqljsonb | 会话/审计/注册表都进 PG；不引 Redis（会话量小） |
| 向量检索 | **pgvector**（已装）+ bge-m3 embedding | 复用现有 ZebraRAG 管道，不新建向量库 |
| 前端 | **React 18 + TS + Vite + antd 5 + Tailwind** | 与 ZebraAdmin 一致；浮窗用 antd Drawer + FloatButton |
| 鉴权 | **复用 RBAC JWT**（HS256）+ 网关权限点 | 与人工操作同一条链路，审计口径统一 |
| 密钥 | `.env` 主密钥 + **Fernet 加密**存 PG | 模型 key 不落明文 |
| 部署 | 本地 uvicorn + **kind** 演练 | 已验证 kind 可被 CICD 读写 |

**刻意不引入的**：LangChain / LangGraph（框架与状态机重叠）、Redis（无必要）、
LiteLLM Proxy（先不加进程，接口留好）、Langfuse（重，先用自家审计表）。

## 7. 数据模型（新增表，全部在 `zebra_cicd` 库）

| 表 | 关键字段 | 用途 |
|---|---|---|
| `agent_model` | provider, model, base_url, key_cipher, cost_in, cost_out, enabled, is_default | 模型配置 |
| `agent_session` | user_id, title, page_ctx, model, created_at | 会话 |
| `agent_message` | session_id, role, content, tool_calls jsonb, tokens | 消息 |
| `agent_llm_call` | trace_id, session_id, model, prompt_tokens, completion_tokens, cost, latency_ms, status | 模型调用审计 |
| `agent_tool` | tool, service, perm, risk, verify_rule, enabled, desc | 能力注册（由 catalog.yaml 导入） |
| `agent_skill` | name, version, desc, path, hash, enabled, scope | skill 注册（内容仍在文件） |
| `agent_binding` | subject(user:/role:), tool_pattern, skill_name, allowed | 绑定 |
| `agent_budget` | subject, daily_tokens, daily_cost, used_* | 预算 |

复用（不改）：`agent_tool_call` / `agent_approval` / `agent_incident` / `agent_trace`。

## 8. 分期与验收

| 期 | 内容 | 验收（可验证） | 工期 |
|---|---|---|---|
| **N0** | 模型层：ModelGateway + `agent_model` + `agent_llm_call` | 配两个 provider（如 DeepSeek / 本地 Ollama），同一 prompt 都能回；每次调用在库里有 token 与成本 | 2–3 天 |
| **N1** | 小马 MVP：assistant 服务 + SSE + 浮窗；只读工具 | 浮窗问「集群里现在有哪些 pod」→ 回答含真实 pod 名；问「事件 #12 为什么卡着」→ 引用时间线；越权工具调用被网关 403 且审计留痕 | 4–5 天 |
| **N2** | 能力管理页：MCP 工具表 / Skill 表 / 模型配置 | 页面停用某工具 → 小马立刻不能调（同一会话内验证）；给角色绑 skill → 只对该角色生效 | 3–4 天 |
| **N3** | 写操作闭环：模型提议 → 审批 → 执行 → Verify | 小马提议改某用户昵称 → 页面批准 → 执行成功 → Verify 通过 → 可回滚；未批准时执行被拒 | 3–4 天 |
| **N4** | 预算 + 多模型路由 + 回归评测 | 超日预算被拒并提示；10 条回归问题答对 ≥8；成本看板出数 | 3 天 |

合计约 **3–4 周**（按每次 4–5 小时连续作业估），每期结束交付可运行版本 + 验收证据。

## 9. 留给实现者的决定

- 会话上下文裁剪策略（保留最近 N 轮 vs 摘要压缩）：先做「最近 8 轮 + 摘要」，N 可调；
- skill 的内容解析（只做 frontmatter 元数据，正文进上下文时按需截断）；
- 浮窗的页面上下文注入范围（先做：当前路由 + 选中的 incident/cluster id）；
- 是否把 `zebra_mcp` 拆成「registry 包」+「两种传输外壳」（预期是拆，代码量小）。
