# zebra-mcp · ZebraOps 的 agent 工具面

把契约（168 条路由 / 155 权限点）收敛成 **24 个工具 / 159 个动作**，以 MCP server 形式暴露给 AI Agent。
所有调用都经过网关（`/rbac` `/cicd` `/admin`），等价于当前登录用户的操作。

## 组成

| 文件 | 作用 |
|---|---|
| `tools/gen_catalog.py` | 从 `contracts/routes_actual.yaml` 生成 `tools/catalog.yaml`（分组、排除、风险聚合、gateway 路径换算） |
| `tools/catalog.yaml` | 工具目录（提交进仓库，供 CI 校验漂移） |
| `mcp_server/zebra_mcp/server.py` | MCP server 实现（动态注册工具、鉴权、审计） |
| `mcp_server/smoke_test.py` | 裸 JSON-RPC 端到端自测：握手 → 列表 → 真实调用 |

## 收敛规则

1. **粒度跟资源走**：工具名 `{服务}_{资源}`（如 `rbac_users`），动作用 `action` 参数表达
2. **动作 id 唯一**：同一资源下重复的 action 用路径尾段区分（`get_one` / `get_job` / `get_roles`）
3. **排除三类**：swagger / docs / health；`login` 不是资源，不生成工具
4. **风险取最高**：工具带 `risk_max`，单个动作仍各自标注 `read/write/destructive`

实测收敛结果：`168 路由 → 排除 9 → 159 个动作 / 24 个工具`（read 64 / write 63 / destructive 32）。

## 运行

```bash
# 依赖（独立 venv，避免污染其他服务）
uv venv F:/code/.venv-mcp --python 3.11
uv pip install "mcp<2" httpx pyyaml --python F:/code/.venv-mcp/Scripts/python.exe

# 生成/校验目录
python tools/gen_catalog.py
python tools/gen_catalog.py --check     # CI 用，漂移则退出 1

# 自测（会真实调用网关）
F:/code/.venv-mcp/Scripts/python.exe mcp_server/smoke_test.py
```

## 关键设计决定

- **写操作默认关闭**：只有 `ZEBRA_ALLOW_WRITE=1` 才暴露 write 动作；`destructive` 在 v1 永远不暴露。
- **不自己管权限**：server 只负责带 token 调网关，授权由 Gateway + RBAC 决定（on-behalf-of）。
- **审计落盘**：每次调用写一条 `logs/tool_calls.jsonl`（时间、工具、action、权限点、风险、HTTP 状态、耗时），后续接 `agent_tool_call` 表。
- **兼容 mcp 1.x / 2.x**：2.x 把 `FastMCP` 改名 `MCPServer` 且构造参数不同，代码里做了双栈适配。

## 已知问题

1. `GET /api/users/{user_id}` **上游 500** —— ZebraRBAC 的响应模型（`user_id/superuser/status/ctime`）与返回对象不匹配（`ResponseValidationError`）。这是被测系统的真实缺陷，工具层如实上报 `http_status: 500`。
2. 参数校验目前靠 `params` / `query` / `body` 三个自由对象，下一步应按 OpenAPI 生成 JSON Schema。
3. 审计只落 JSONL，还没写 PG 的 `agent_tool_call`。
