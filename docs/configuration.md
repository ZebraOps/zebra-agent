# 配置参考（本仓库）

ZebraAgent 的多数开关在 **DB / platform_config**，而非 env：

| 位置 | 说明 |
|---|---|
| `platform_config` | 模型、检索、功能开关（`feature.agent.write_enabled` 等），30s 热生效 |
| `/agent/models` | 模型配置（DB 存 Fernet 密文，key 只写不读） |
| `/agent/capabilities` | 工具/技能对角色可见性（无绑定=只读） |
| `/agent/mcp` | 外部 MCP 服务器登记 |

| 环境变量 | 说明 |
|---|---|
| `ZEBRA_ALLOW_WRITE` | 是否注册写工具（默认关）；受 `feature.agent.write_enabled` 约束 |
| `ZEBRA_INTERNAL_TOKEN` | 内部令牌 |
| 模型 key | 不入库明文，经 `/agent/models` 写入（密文存储） |

> `agent_api` 必须从仓库根用 `-m uvicorn agent_api.app:app` 启动。
