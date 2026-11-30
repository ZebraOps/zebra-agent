# 数据模型（本仓库）

所属库：agent 控制面（按实际部署所在库）。迁移方式：`db/*.sql` 片段（幂等，初始化时执行）。

## 表

| 表 | 说明 |
|---|---|
| `agent_trace` | 一次会话的调用链（`trace_id` 贯穿） |
| `agent_tool_call` | 每次工具调用：参数、结果、`verify_status`、`rollback_of` |
| `agent_approval` | 审批单（pending/approved/…/rolled_back）+ pre_state 快照 |
| `agent_writes` | 写操作两阶段记账（`v_orphan_writes` 对账） |
| `agent_incident` | 事件状态机 |
| `agent_session` / `agent_message` / `agent_memory` | 会话、消息、长期记忆 |
| `agent_tool` / `agent_skill` / `agent_capability`(+`_binding`) | 工具/技能/能力绑定 |
| `agent_model` / `agent_llm_call` | 模型配置（Fernet 密文）/ 计费 |
| `agent_mcp_server` | 外部 MCP 服务器登记 |
| `platform_config` | 平台开关（L1，30s 热生效） |

## 要点

- 视图 `v_unverified_writes` / `v_orphan_writes` 暴露未验证/中断的写入。
- 审计表常与 `zebra_cicd` 同库（需频繁 JOIN 发布记录）；生产化按时间分区。


> 平台级数据模型汇总见 `zebra-ops/docs/data-model.md`。
