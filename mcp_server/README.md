# zebra-mcp · ZebraOps 的 Agent 工具面

把跨服务路由契约（`contracts/routes_actual.yaml`，367 条业务路由）收敛成 **67 个契约工具 / 338 个动作**，加上 **4 个控制面工具** 与 **1 个知识库工具 `rag_query`**，共 **72 个 MCP 工具**（只读模式下为 65 个契约工具 / 70 个 MCP 工具）暴露给小马与外部 MCP 客户端。
所有业务调用都经过网关（`/rbac` `/cicd` `/rag` `/alert` `/job` `/admin`），携带发起人 JWT，权限等价于当前登录用户。

## 组成

| 文件 | 作用 |
|---|---|
| `scripts/extract_routes.py` | 从各后端仓库源码抽取真实路由清单 → `contracts/routes_actual.yaml`（覆盖 RBAC / CICD / Gateway / Alert / Job） |
| `tools/gen_catalog.py` | 从 `contracts/routes_actual.yaml` 生成 `tools/catalog.yaml`（资源分组、排除、风险聚合、网关路径换算） |
| `tools/catalog.yaml` | 契约工具目录（67 个工具 / 338 个动作，入库供契约漂移检查） |
| `mcp_server/zebra_mcp/server.py` | MCP server 实现（动态注册工具、on-behalf-of 鉴权、审批门禁、两阶段审计与 Verify） |
| `mcp_server/zebra_mcp/control_tools.py` | 4 个控制面工具（`incident_list` / `incident_open` / `incident_advance` / `approval_list`） |
| `mcp_server/zebra_mcp/knowledge_tools.py` | `rag_query` 知识库检索问答工具 |
| `mcp_server/smoke_test.py` | JSON-RPC 端到端自测：握手 → 工具列表 → 真实调用 |
| `mcp_server/rag_tool_check.py` | 单独验证 `rag_query` 工具链路 |

## 收敛规则

1. **粒度跟资源走**：工具名 `{服务}_{资源}`（如 `rbac_users`），动作用 `action` 参数表达；K8s 路径额外按 `/clusters/{id}/<sub>` 拆成 `cicd_k8s_pods` / `cicd_k8s_workloads` 等 15 个精细子工具。
2. **动作 ID 唯一**：同一资源下重复的动作按路径尾段区分（如 `get_one` / `get_job` / `get_roles`）。
3. **排除模型不可直调或严禁自批的端点**：`/terminal`（WebSocket）、`/download`（tar 流）、`/upload`（multipart）、swagger / health / 登录、内部端点及所有人工审批决定端点（`/approve`、`/reject`、`/decide`）共 29 条不生成工具。
4. **风险分级**：工具带 `risk_max`，单个动作各自标注 `read` / `write` / `destructive`。

当前收敛结果：`367 条业务路由 → 排除 29 条 → 338 个动作 / 67 个契约工具`（按服务：`cicd 32 / alert 15 / rbac 13 / job 6 / gateway 1`；按动作风险：`read 159 / write 131 / destructive 48`；按工具 `risk_max` 计：纯只读 21 个、含写 12 个、含高危 34 个）。

## 运行

```bash
# 依赖（建议在独立虚拟环境中安装）
python -m venv .venv-agent
# Windows: .venv-agent\Scripts\pip install -r deploy/ci/requirements-test.txt "mcp<2" httpx pyyaml
# Linux/macOS: .venv-agent/bin/pip install -r deploy/ci/requirements-test.txt "mcp<2" httpx pyyaml

# 生成 / 校验工具目录（从仓库根执行）
python tools/gen_catalog.py
python tools/gen_catalog.py --check     # 漂移检查，不一致则退出 1

# 端到端自测（需本地网关与后端已启动）
python mcp_server/smoke_test.py
python mcp_server/rag_tool_check.py
```

## 关键设计决定

- **写操作默认关闭**：默认仅暴露 `read` 动作；显式开启写模式且 `feature.agent.write_enabled=true` 时才暴露 `write` 动作；`destructive` 动作与 `approval_decide` 永远不暴露给模型。
- **不自建第二套权限**：server 只负责携带发起人 token 调网关，功能点与资源级授权统一由 Gateway + RBAC 判定。
- **数据库两阶段审计 + 文件兜底**：写操作执行前先在 `agent_tool_call` 预记账（同时保留 `logs/tool_calls.jsonl` 日志），执行与 Verify 完成后回写终态；若进程中途崩溃，由 `v_orphan_writes` 视图显式暴露孤儿写操作。
- **兼容 `mcp` 1.x / 2.x**：对 `FastMCP` / `MCPServer` 构造参数差异做了双栈适配。

## 写操作的治理链路

```text
dry_run=true                → 只回 would_call 预览与风险信息，不落审批、不执行
不带 approval_id            → 采集执行前快照 pre_state，建审批单（agent_approval），返回 pending_approval
人工审批                    → 控制台 /agent/approvals（或对话卡片内联批准）或 approval_cli：<operator>
带 approval_id 再调         → 校验 tool/action/参数指纹/审批状态 → 执行 → 回写 executed
执行后自动 Verify           → 按三层 verify_rules 回查业务状态，写 verify_status
```

Verify 规则覆盖全部 **179 个非只读动作**（未覆盖 **0**）：
- `tools/verify_rules.yaml`：81 条（77 个独立动作）手写高优先级强断言规则；
- `tools/verify_rules.auto.yaml`：18 条按创建返回 `id` 自动回查规则；
- `tools/verify_rules.generated.yaml`：149 条按路径形状生成的基线规则（`strong 112 / medium 15 / weak 22`），加 30 条显式标注原因的不可验证动作 = 179；三层合并去重后运行时共 **154 条有效验证规则**。

## Incident 状态机

```bash
python -m zebra_mcp.incident_cli new "订单服务 5xx 升高" --severity high --by <operator> --symptom "..."
python -m zebra_mcp.incident_cli advance <id> hypothesize --by <operator> --hypothesis "..."
python -m zebra_mcp.incident_cli advance <id> plan --by <operator> --plan-file plan.json
python -m zebra_mcp.incident_cli advance <id> awaiting_approval --by <operator> --approval-id 8
python -m zebra_mcp.incident_cli advance <id> acting --by <operator> --tool-call-ids 14
python -m zebra_mcp.incident_cli advance <id> verifying --by <operator> --verify-file verify.json
python -m zebra_mcp.incident_cli advance <id> closed --by <operator> --note "..."
```

状态机强约束：非法迁移拒绝、缺必填字段拒绝、审批未批准不能进入 `acting`；若审批被人工拒绝，系统自动将处于 `awaiting_approval` 的事件回退至 `plan` 阶段以便重新制定方案。每次迁移写一条 `agent_incident_event`，`v_incident_timeline` 即审计回放页数据源。

## 回滚

```bash
python -m zebra_mcp.rollback_cli <approval_id> --by <operator> [--dry-run]
```

依据审批单保存的 `pre_state`（执行前快照）回放恢复，适用于 `PUT` / `PATCH` 更新类动作；回滚调用同样写入 `agent_tool_call`，并通过 `rollback_of` 指向原执行记录。

## 当前边界

1. 生成器基线规则中保留 22 条 `weak` 级别断言（由单测硬门禁限制在 `<= 25` 条且逐条注明客观原因，主要针对无持久读回状态的即时连通性探测或一次性触发接口）。
2. `create` 类动作的逆操作属于 `destructive` 删除，默认不自动开放，需人工处置或走专门预案。
