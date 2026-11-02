# 小马（Xiaoma）· 平台内置运维助手

只读阶段（N1）的实现：模型可换、工具走 RBAC、每次调用留审计。

## 起服务

```bash
# 1) 先确保底座在跑（网关 4121 / 控制面 4125 / kind）
# 2) 配一个模型（key 会被 Fernet 加密后入库）
F:/code/.venv-mcp/Scripts/python.exe -m assistant.model_cli add \
  --provider deepseek --model deepseek-chat \
  --base-url https://api.deepseek.com/v1 \
  --key sk-xxxx --cost-in 0.001 --cost-out 0.002
F:/code/.venv-mcp/Scripts/python.exe -m assistant.model_cli set-default <id>
F:/code/.venv-mcp/Scripts/python.exe -m assistant.model_cli list

# 3) 起服务（默认 127.0.0.1:4126）
F:/code/.venv-mcp/Scripts/python.exe -m assistant.api
# 或：ZEBRA_ASSISTANT_PORT=4126 python -m assistant.api
```

没有模型额度时，可以用本地桩跑通链路（工具是真的，只有模型是假的）：

```bash
python tools/stub_model_server.py            # 4199
python -m assistant.model_cli add --provider stub --model stub-1 \
  --base-url http://127.0.0.1:4199/v1 && python -m assistant.model_cli set-default <id>
```

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/assistant/chat` | SSE：`session` → (`tool_start` → `tool_end`)* → `answer` → `done` |
| GET | `/assistant/sessions` | 当前用户的会话列表 |
| GET | `/assistant/sessions/{id}/messages` | 会话消息（别人的一律 404） |
| GET | `/health` | 健康检查 |

所有接口要求 RBAC 的 JWT，且带 `agent:read` 权限点；工具调用使用**调用者自己的 token**，
所以小马能看到的、能改的，永远不超过这个人本身。

## 关键设计

- **模型可换**：`agent_model` 表 + `ModelGateway`（OpenAI 兼容），换 provider 只改配置
- **写操作不在本期**：`allow_write=False` 时只暴露 read 动作与只读控制面工具；
  审批（approve/decide）永远不提供给模型
- **审计**：`agent_llm_call`（token/成本/延迟）与 `agent_tool_call` 共用同一个 `trace_id`
- **会话隔离**：`agent_session.user_id` 存 JWT 的 `sub`，别人的会话一律 404

## 测试

```bash
F:/code/.venv-mcp/Scripts/python.exe -m pytest tests/ -q     # 39 passed
F:/code/.venv-mcp/Scripts/python.exe eval/run_eval.py        # 10/10 工具契约
```
