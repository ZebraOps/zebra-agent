# AI Native 设计：工具面、授权、审批、验证

> 最后核对：2026-12 ｜ 这套设计的核心不是「接入大模型」，而是**让模型的动作可被授权、可被验证、可被回放**。

## 1. 三条不可绕过的边界

| 边界 | 实现方式 | 违反会怎样 |
|---|---|---|
| agent 不直连数据库 / K8s | 小马进程内没有任何 DB / K8s 客户端，只有 MCP 工具 | 代码审查直接拒绝 |
| 授权在网关 | 工具调用带 on-behalf-of JWT，权限 = 发起人权限 ∩ 工具上限 | 越权返回 403，工具层不兜底 |
| 写操作必须 dry-run + 审批 + Verify + 回滚声明 | `registry.py` 闭环执行与覆盖测试门禁 | 缺一项不给模型调用资格 |

## 2. 工具面：287 路由 → 270 动作 → 46 契约工具（MCP 共 51 工具）

工具不是接口的镜像，是**动作的语义聚合**。287 条业务路由（`rbac 93 / cicd 177 / gateway 17`）排除 17 条 WebSocket / 文件流 / 登录端点后暴露 **270 个动作**（`read 126 / write 107 / destructive 37`），按资源收敛为 **46 个契约工具**（按 `risk_max`：**`read 13 / write 8 / destructive 25`**）；其中 K8s 相关接口按子资源拆分为 `cicd_k8s_pods`、`cicd_k8s_workloads`、`cicd_k8s_cluster` 等 15 个精细子工具。MCP Server 另注册 4 个控制面工具与 1 个 `rag_query`，合计 **51 个 MCP 工具**。

```yaml
# tools/catalog.yaml 摘录
- name: cicd_k8s_pods
  service: cicd
  resource: k8s_pods
  risk_max: destructive
  actions:
    - { id: get_pods, action: get,    risk: read,        method: GET,    gw_path: /cicd/api/k8s/clusters/{cluster_id}/pods }
    - { id: get_logs, action: get,    risk: read,        method: GET,    gw_path: /cicd/api/k8s/clusters/{cluster_id}/pods/{pod}/logs }
    - { id: delete,   action: delete, risk: destructive, method: DELETE, gw_path: /cicd/api/k8s/clusters/{cluster_id}/pods/{namespace}/{name} }
    - { id: exec,     action: exec,   risk: destructive, method: POST,   gw_path: /cicd/api/k8s/clusters/{cluster_id}/pods/{pod}/exec }
```

模型看到的是 `cicd_k8s_pods(action="get_pods", cluster_id=1)`，不是手拼 URL。

**按动作风险裁剪枚举可见性**：只读模式下并不是粗暴隐藏整个工具，而是将工具内非 `read` 的写 / 高危动作直接从 `action` 枚举中裁掉（若裁剪后无任何可读动作，才隐藏整个工具）；模型在只读模式下仍能用 `cicd_k8s_pods` 查 Pod 与日志，但连传入 `delete` / `exec` 动作的机会都没有。

## 3. 授权：on-behalf-of

```text
用户点点鼠标（发起人 = user:1）
   │
   ▼
小马 runtime 拿「发起人」的 JWT（不是服务账号）
   │
   ▼
MCP → Gateway：Authorization: Bearer <发起人 JWT>
   │
   ▼
RBAC 判定：这个人的角色有没有 GET /cicd/api/k8s/clusters/{cluster_id}/pods
```

结果：**小马永远不会比操作它的人权限更大**。管理员用它能改集群，只读用户用它只能看。

`agent-mcp` 服务账号只用于「平台自身的后台动作」，不让它跑用户对话。

## 4. 写操作五步

```text
1. dry_run      算出"会发生什么"，不落库
2. approval     生成审批单（含 pre_state 快照），等人批准
3. execute      执行真实请求（两阶段记账：先记 in-flight，再补结果）
4. verify       按 verify_rules*.yaml 回查真实状态
5. rollback     失败时按 rollback_rules.yaml 白名单字段撤回
```

实测例（incident #13）：改应用探针 `/readyz` → `/healthz`

| 步骤 | 证据 |
|---|---|
| dry-run | 差异只有 1 个字段 |
| 审批 | approval #16，actor = 人（`page`） |
| 执行 | `agent_tool_call` #449 |
| verify | `verify_status = verified`（回查 `/healthz` 已生效） |
| 回滚 | `agent_tool_call` #451，`rollback_of = 449`，approval → `rolled_back` |

## 5. 验证强度：不假装都能验

全平台共 **144 个非只读动作**（`107 write + 37 destructive`）。生成器基线（`gen_verify_all.py --check`）产出 **126 条验证规则 + 18 条明确不可验证 = 144（未覆盖 0）**：

| 强度 | 数量（生成器基线） | 断言什么 | 例 |
|---|---|---|---|
| strong | 47 | 具体字段值 | 改完后 `GET /apps/{id}` 的 `health_check_path == "/healthz"` |
| medium | 13 | 用返回 `id` 回查 | 创建后拿新 `id` 查一次是否存在 |
| weak | 66 | 只证明接口通（HTTP 2xx） | 改外部配置或触发异步动作 |
| 明确不可验证 | 18 | 明确登记原因 | `cicd_servers.exec`、`cicd_k8s_cluster.connect`（输出只在目标机/瞬时流上） |

运行时叠加三份规则文件（手写 `verify_rules.yaml` 56 条 + 自动 `verify_rules.auto.yaml` 18 条 + 生成器 `verify_rules.generated.yaml` 126 条），按优先级合并去重后共 **131 条有效规则**（仅 13 个动作无规则，均属明确不可验证类）。

**为什么公开 weak 的数量**：因为「接口通了」和「事情做对了」是两件事。把 weak 伪装成 strong，等于给自己发一张假的验收单。

## 6. 能力治理两层

```text
能力层（/agent/capabilities）   →  模型能"看见"什么
       │                             无绑定 = 全部只读；有绑定 = 白名单
       ▼
权限层（RBAC + Gateway）       →  模型"能不能做成"
```

两层都过才执行。这样「给某个角色开放 K8s 重启」和「给这个角色开放审批权」是两件独立的事。

## 7. 技能（Skill）：三条生效路径

| 路径 | 机制 | 场景 |
|---|---|---|
| 目录常驻 | 技能名 + 一句说明进 system prompt | 模型知道自己有哪些技能 |
| 匹配预载 | 按问题分词匹配，最多预载 1 个正文 | 问 "CrashLoopBackOff 怎么排查" 自动带上排障技能 |
| 主动加载 | 模型调 `load_skill(name=...)`，参数是枚举 | 模型自己判断需要哪个 |

技能正文存 DB（`agent_skill.body`），文件只做一次性导入；每次保存留不可变快照，回退本身也留记录。

## 8. 记忆三层

| 层 | 表 | 用途 |
|---|---|---|
| 会话历史 | `agent_session` / `agent_message` | 找回上次对话的上下文 |
| 长期记忆 | `agent_memory` | 记住「这台机器的 PG 在 15432」这类事实 |
| 历史检索 | `recall_history` 工具 | 从旧会话里捞相关片段 |

记忆是**软删除**：归档后不再注入 prompt，但可恢复。淘汰（衰减）同样走软删——因为「删错了」没有第二次机会。

## 9. 计费

三段计价（缓存命中 / 未命中 / 输出）+ 峰谷半价：

| 项 | 单价（元 / 1K token） |
|---|---|
| 输入·未命中 | 0.002 |
| 输入·命中 | 0.00004 |
| 输出 | 0.008 |

实测一次 4218 prompt（3968 命中 / 250 未命中 / 85 输出）= **¥0.001339**，比「全按未命中」粗算省 6.6 倍。所以上下文工程（把稳定的部分放前面）不只是省钱，也更快。

## 10. 已知边界

- **外部 MCP 服务器**：已支持通过 stdio / HTTP 常驻会话接入小马 runtime（工具名加 `mcp_<server>__` 前缀），目前工具清单做 **60 秒内存缓存**，暂不支持服务端热推送变更通知。
- **高危删除类动作**：写模式只放开 `read` / `write`，`destructive`（如 `delete` / `exec`）仍不暴露给模型。
- **验证规则收敛中**：生成器基线 126 条验证规则里仍有 **66 条 weak**（`strong 47 / medium 13`），还在持续向 strong 升级。
- **异常行为统计**：真实模型的异常行为（编造工具名、多 `tool_call`、忽略工具结果）**缺任务级回归评测统计**，目前主要靠审计观察。
