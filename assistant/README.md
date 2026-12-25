# 小马（Xiaoma）· 平台内置运维助手

ZebraOps 平台全局可召唤的 AI 运维助手运行时（默认端口 `4126`）：模型可热切、工具受 RBAC 发起人权限约束、写操作走「dry-run → 人工审批 → 执行 → Verify → 可回滚」闭环，全链路按 `trace_id` 落库审计。

## 起服务

```bash
# 1) 先确保底座在跑（网关 4121 / 控制面 4125 / PostgreSQL），并从仓库根目录操作
# 2) 配一个模型（API Key 会以 Fernet 密文入库，接口只写不读）
python -m assistant.model_cli add \
  --provider deepseek --model deepseek-chat \
  --base-url https://api.deepseek.com/v1 \
  --key sk-xxxx --cost-in 0.001 --cost-out 0.002
python -m assistant.model_cli set-default <id>
python -m assistant.model_cli list

# 3) 起服务（默认 127.0.0.1:4126）
python -m uvicorn assistant.api:app --host 127.0.0.1 --port 4126
```

没有外部模型额度时，可以用本地桩跑通完整工具与检索链路（工具是真的，只有模型是确定性桩）：

```bash
python tools/stub_model_server.py            # :4199
python -m assistant.model_cli add --provider stub --model stub-1 \
  --base-url http://127.0.0.1:4199/v1 && python -m assistant.model_cli set-default <id>
```

## 核心接口

| 路由分组 | 代表路径 | 说明 |
|---|---|---|
| 对话与审批续跑 | `POST /assistant/chat`、`POST /assistant/resume` | SSE 流式对话；写操作触发审批后通过 `/assistant/resume` 续跑并自动 Verify |
| 会话与附件 | `GET /assistant/sessions`、`GET /assistant/sessions/{id}/messages`、`POST /assistant/files` | 按用户 `sub` 严格隔离会话（他人会话一律 404），支持对话上传文本/日志附件 |
| 能力与技能治理 | `/assistant/capabilities/{tools,skills,bindings,sync}` | 工具白名单、Skill 版本历史与回滚、角色/用户能力绑定、契约目录同步 |
| 模型管理 | `/assistant/models`、`POST /assistant/models/{id}/{default,test}` | 模型增删改、设默认与连通性实测（Fernet 加密存储） |
| 长期记忆 | `/assistant/memory`、`/archived`、`/{id}/restore`、`/prune` | 用户级记忆软删、归档恢复与清理 |
| 外部 MCP | `/assistant/mcp/servers`、`POST .../probe` | 外部 MCP 服务器登记、探测与常驻会话挂载（`mcp_<server>__<tool>`） |
| 观测与统计 | `GET /health`、`GET /metrics`、`GET /assistant/tool-stats` | 健康检查、Prometheus 指标与工具调用统计 |

所有业务接口要求 RBAC JWT；工具调用使用**发起人自己的 token（on-behalf-of）**转发网关，因此小马能看到的、能改的，永远不超过当前登录用户本身的权限。

## 关键设计

- **模型可换**：`agent_model` 表 + `ModelGateway`（OpenAI 兼容协议），可在控制台 `/agent/models` 热切并按缓存命中/未命中/输出分段计费。
- **受控写模式**：只读模式下自动从工具 `action` 枚举中裁掉非 `read` 动作；开启写模式（且平台开关 `feature.agent.write_enabled=true`）后放开 `write` 动作，强制经过审批与执行后 Verify；`destructive` 高危动作与 `approval_decide` 永远不下发给模型。
- **两阶段审计**：`agent_llm_call`（token / 成本 / 延迟）与 `agent_tool_call`（调用前预记账、执行后回写状态与验证结果）共用同一个 `trace_id`，异常中断由 `v_orphan_writes` 视图对账。
- **会话隔离**：`agent_session.user_id` 绑定 JWT 的 `sub`，跨用户访问一律返回 404。

## 测试

```bash
# 从 ZebraAgent 仓库根目录执行
python -m pytest tests -q
```
