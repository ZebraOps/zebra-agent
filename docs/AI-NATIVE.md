# AI Native 设计：工具面、授权、审批、验证

> 这套设计的核心不是"接入大模型"，而是**让模型的动作可被授权、可被验证、可被回放**。

## 1. 三条不可绕过的边界

| 边界 | 实现方式 | 违反会怎样 |
|---|---|---|
| agent 不直连数据库 / K8s | 小马进程内没有任何 DB / K8s 客户端，只有 MCP 工具 | 代码审查直接拒绝 |
| 授权在网关 | 工具调用带 on-behalf-of JWT，权限 = 发起人权限 ∩ 工具上限 | 越权返回 403，工具层不兜底 |
| 写操作必须 dry-run + 审批 + Verify + 回滚声明 | `registry.py` 三阶段执行 | 缺一项不给模型调用资格 |

## 2. 工具面：168 → 28

工具不是接口的镜像，是**动作的语义聚合**。

```yaml
# tools/catalog.yaml 摘录
cicd_k8s:
  name_zh: Kubernetes 集群
  risk_max: destructive
  actions:
    list:      { method: GET,  path: /cicd/api/k8s/clusters }
    get_pods:  { method: GET,  path: /cicd/api/k8s/clusters/{id}/pods }
    delete:    { method: DELETE, path: /cicd/api/k8s/clusters/{id}/pods/{name} }
    restart:   { method: POST, path: /cicd/api/k8s/clusters/{id}/deployments/{name}/restart }
```

模型看到的是 `cicd_k8s(action="get_pods", cluster_id=1, namespace="kube-system")`，不是拼 URL。

**风险上限（risk_max）决定可见性**：`destructive` 的工具在读模式下不会出现在 tools 列表里，模型连"想调用"的机会都没有。

## 3. 授权：on-behalf-of

```
用户点点鼠标（发起人 = user:1）
   │
   ▼
小马 runtime 拿「发起人」的 JWT（不是服务账号）
   │
   ▼
MCP → Gateway：Authorization: Bearer <发起人 JWT>
   │
   ▼
RBAC 判定：这个人的角色有没有 GET /cicd/api/k8s/clusters/{id}/pods
```

结果：**小马永远不会比操作它的人权限更大**。管理员用它能改集群，只读用户用它只能看。

`agent-mcp` 那个服务账号只用于"平台自身的后台动作"，不让它跑对话。

## 4. 写操作五步

```
1. dry_run      算出"会发生什么"，不落库
2. approval     生成审批单（含 pre_state 快照），等人批准
3. execute      执行真实请求（两阶段记账：先记 in-flight，再补结果）
4. verify       按 verify_rules.yaml 回查真实状态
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

| 强度 | 数量 | 断言什么 | 例 |
|---|---|---|---|
| strong | 38 | 具体字段值 | 改完后 `GET /apps/{id}` 的 `health_check_path == "/healthz"` |
| medium | 13 | 用返回 id 回查 | 创建后拿新 id 查一次是否存在 |
| weak | 41 | 只证明接口通（HTTP 2xx） | 改镜像仓库配置 |
| 不可验证 | 3 | 明确写原因 | `cicd_servers.exec`（要在目标机上看输出） |

**为什么公开 weak 的数量**：因为"接口通了"和"事情做对了"是两件事。把 weak 伪装成 strong，等于给自己发一张假的验收单。

## 6. 能力治理两层

```
能力层（/agent/capabilities）   →  模型能"看见"什么
       │                             无绑定 = 全部只读；有绑定 = 白名单
       ▼
权限层（RBAC + Gateway）       →  模型"能不能做成"
```

两层都过才执行。这样"给某个角色开放 K8s 重启"和"给这个角色开放审批权"是两件独立的事。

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
| 长期记忆 | `agent_memory` | 记住"这台机器的 PG 在 5432"这类事实 |
| 历史检索 | `recall_history` 工具 | 从旧会话里捞相关片段 |

记忆是**软删除**：归档后不再注入 prompt，但可恢复。淘汰（衰减）同样走软删——因为"删错了"没有第二次机会。

## 9. 计费

三段计价（缓存命中 / 未命中 / 输出）+ 峰谷半价：

| 项 | 单价（元 / 1K token） |
|---|---|
| 输入·未命中 | 0.002 |
| 输入·命中 | 0.00004 |
| 输出 | 0.008 |

实测一次 4218 prompt（3968 命中 / 250 未命中 / 85 输出）= **¥0.001339**，比"全按未命中"粗算省 6.6 倍。所以上下文工程（把稳定的部分放前面）不只是省钱，也更快。

## 10. 已知边界

- 外部 MCP 服务器只能登记/探测，**没有接入 runtime**。
- 写模式只放开 read / write，`delete` 仍不暴露给模型。
- 41 条 weak 验证没有升级成 strong。
- 真实模型的异常行为（编造工具名、多 tool_call、忽略工具结果）**缺统计**，只靠人工观察。
