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
              ┌────────────▼──────────────────┐
              │ MCP server (28 tools)         │
              │ 读工具直连 / 写工具走审批       │
              └────────────┬──────────────────┘
                           │ on-behalf-of JWT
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
├── agent_api/            # 控制面 HTTP：incident、approval、writes 对账、resume
├── contracts/            # 路由与权限契约（自动抽取 + 校验）
├── db/                   # 审计、能力、记忆、审批、事件等建表脚本
├── tools/                # catalog.yaml / verify_rules.yaml / rollback_rules.yaml + 生成器
├── eval/                 # 小马评测集
├── tests/                # pytest（90+ 用例）
├── skills/               # 技能示例（技能正文以 DB 为准）
└── deploy/               # compose、Dockerfile、本地 env 模板
```

## 五条地基约束（任何代码不得绕过）

1. **agent 不直连数据库、不直连 K8s** —— 一切动作必须是一次工具调用。
2. **授权在 Gateway** —— 工具调用带 on-behalf-of JWT，用**发起人**权限求交集。
3. **写操作必须 dry-run + 审批 + Verify + 回滚声明**，缺一项不给模型调用资格。
4. **每个决策落 trace 与审计**（`trace_id` 贯穿 plan → tool → result → verify）。
5. **审批必须人工** —— 没有 `approval_decide` 工具，否则等于自己批自己。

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

`tools/catalog.yaml` 登记 95 个写操作，`tools/verify_rules.yaml` 生成 92 条规则：

| 强度 | 数量 | 含义 |
|---|---|---|
| strong | 38 | 断言具体字段值 |
| medium | 13 | 用返回 id 回查 |
| weak | 41 | 只证明接口通 |
| 不可验证 | 3 | `cicd_servers.exec`、`cicd_k8s.connect`、`cicd_linux_machines.connect`（已写明原因） |

`tests/test_verify_coverage.py` 守护：每条写操作必须有规则或明确标注不可验证，且 strong/medium 必须含具体断言。

## 测试

```bash
cd F:/code/ZebraAgent
F:/code/.venv-mcp/Scripts/python.exe -m pytest tests -q      # 90+ passed
```

覆盖：能力裁剪、写入原子性（两阶段记账 + `v_orphan_writes` 对账）、验证规则覆盖、记忆软删/恢复、会话归属、标题生成拒绝「答案当标题」等。

## 常用命令

```bash
python tools/extract_routes.py     # 重新抽取路由契约（源码改了就跑）
python tools/check_contracts.py    # 校验契约：漂移、缺权限点、风险冲突
python tools/gen_verify_all.py     # 按路径形状生成验证规则
python tools/introspect_lists.py   # 对真实接口探字段（不猜字段名）
```

## 已知限制

- **外部 MCP 服务器未接入 runtime**：`/agent/mcp` 只支持登记 / 探测 / 启停，小马实际只有平台自带的 28 个工具。
- **destructive 动作不暴露给模型**：写模式只放开 read / write。
- **写-记账不是数据库事务**：已做两阶段 + 对账视图，中断窗口内仍可能「值改了、结果没补」。
- **41 条 weak 验证**：接口通了不等于结果对了。
- **真实模型行为分布缺评测**：多 tool_call、编造工具名、不按结果继续等仍缺统计。
- **无 CI**：测试靠本地跑。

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
