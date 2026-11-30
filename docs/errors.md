# 错误码（本仓库）

通用约定（HTTP 语义、信封结构、CORS 空 body 403 等）见 `zebra-ops/docs/errors.md`。以下为本仓库特有：


| 返回/场景 | 含义 |
|---|---|
| `pending_approval` + `approval_id` | 写操作已建审批单，人工批准后携 id 重调 |
| 403 / 能力未绑定 | 角色无该工具/动作权限 |
| 审批重复投票 / 自批 | 拒绝（审批是人，无 `approval_decide` 工具） |
| `model_failed` | 模型不可用，检查 `/agent/models` 与额度 |

> 平台统一错误约定：`zebra-ops/docs/errors.md`。
