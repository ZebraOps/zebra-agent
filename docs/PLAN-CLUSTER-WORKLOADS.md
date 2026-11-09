# 集群管理 → 工作负载工作台（含小马诊断闭环）改造方案

> 目标：把「集群管理」从"一个 Pod 列表"升级成**以工作负载为中心的观测与操作台**，并让小马能在任意一层一键接手排查。

---

## 1. 现状（真实代码位置）

| 能力 | 现状 | 位置 |
|---|---|---|
| 集群列表/详情 | 只有 CRUD + 连接测试 | `ZebraCICD/internal/api/k8sApi.go` |
| Pod 列表 | `GET /api/k8s/clusters/:id/pods`，一次拉全集群 Pod | 同上 |
| 单个 Deployment | `GET /api/k8s/clusters/:id/deployments/:name` | 同上 |
| 重启 | `POST /api/k8s/clusters/:id/deployments/:name/restart` | 同上 |
| 指标 | **完全没有**（无 metrics-server、无 Prometheus 查询） | — |
| 日志 / 终端 | **没有** | — |
| 小马 | 抽屉已存在，`POST /assistant/chat` 已支持 `page_ctx`（目前只传了 path） | `ZebraAdmin/src/components/Xiaoma.tsx` |

结论：现在这一页能看"有哪些 Pod"，但看不出**这个服务好不好**，也没法就地处理。

---

## 2. 目标形态（三级下钻）

```
集群管理
└─ 集群：kind-zebra
   ├─ 工作负载            ← 新增主视图（按 Deployment/StatefulSet/DaemonSet 分组）
   │   └─ 行：名称 | 类型 | 就绪副本 | CPU | 内存 | 状态 | 最近变更 | 操作
   ├─ Pod 详情            ← 点工作负载进入
   │   └─ 行：Pod 名 | 就绪 | 重启次数 | 节点 | IP | 状态 | CPU | 内存 | 操作
   ├─ Pod 内部            ← 点 Pod 进入（抽屉）
   │   ├─ 容器列表 + 状态（含 lastState/退出码）
   │   ├─ 事件（Events）
   │   ├─ 日志（tail / follow / previous / 多容器切换 / 下载）
   │   └─ 终端（exec 进容器）
   └─ 小马诊断            ← 每一层都有入口，越往下上下文越全
```

三条设计原则：

1. **以工作负载为第一屏**，不是 Pod。运维关心的是"服务是否健康"，Pod 是实现细节。
2. **每一层都能把小马叫上来**，且叫上来时上下文已经打包好，不需要用户复述。
3. **只读优先**：观测/日志/终端默认开放；任何写操作（重启、回滚、扩容、删除 Pod）走审批。

---

## 3. 后端 API 设计

统一挂在 `/api/k8s/clusters/:id` 下，全部走 Gateway + RBAC（on-behalf-of 发起人权限求交集）。

### 3.1 工作负载

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/workloads?namespace=&kind=&keyword=` | 工作负载列表，含副本数、期望副本、状态摘要 |
| GET | `/workloads/:kind/:name` | 单工作负载详情（selector、镜像、更新策略、条件、最近变更时间） |
| GET | `/workloads/:kind/:name/metrics` | 该工作负载下所有 Pod 的 CPU/内存聚合 |
| POST | `/workloads/:kind/:name/restart` | 滚动重启（已有 Deployment 版本，推广到 StatefulSet/DaemonSet） |
| POST | `/workloads/:kind/:name/scale` | 扩缩容 `{replicas}`，dry-run 先返回预期结果 |

数据结构（列表行）：

```json
{
  "name": "zebra-demo", "kind": "Deployment", "namespace": "default",
  "ready": "2/2", "desired": 2, "available": 2, "updated": 2,
  "cpu_milli": 37, "cpu_limit_milli": 500, "cpu_percent": 7.4,
  "mem_bytes": 128974848, "mem_limit_bytes": 536870912, "mem_percent": 24.0,
  "status": "Healthy", "issues": [], "last_change": "2026-11-09T01:12:44Z"
}
```

`issues` 是给小马和前端共用的"异常摘要"，例如 `["1 个 Pod CrashLoopBackOff", "镜像拉取失败: ErrImagePull"]`。

### 3.2 Pod

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/workloads/:kind/:name/pods` | 该工作负载的 Pod 列表（按 `pod-template-hash` 只取当前模板，复用已有逻辑） |
| GET | `/pods/:pod` | Pod 详情：容器状态、重启次数、退出码、lastState、节点、IP、ownerRef |
| GET | `/pods/:pod/events` | 该 Pod 的 Events（按 `involvedObject.name` 过滤，按时间倒序） |
| GET | `/pods/:pod/logs?container=&tail=500&previous=true` | 日志（HTTP 流式，`text/event-stream`） |
| GET | `/pods/:pod/logs/download` | 导出（限制 20MB） |
| WS | `/pods/:pod/exec?container=&shell=` | 终端（见 §5） |

### 3.3 指标

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/metrics/nodes` | 节点 CPU/内存，用于判断"是服务问题还是节点问题" |
| GET | `/metrics/namespace/:ns` | 命名空间汇总，做页面顶部的容量概览 |

---

## 4. 指标从哪来

**第一优先：metrics-server**（K8s 标准，15 秒精度，5 分钟保留）

```bash
# kind 里需要关掉 kubelet 的 TLS 校验
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl -n kube-system patch deployment metrics-server --type=json \
  -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'
```

查询走 `apis/metrics.k8s.io/v1beta1`，用 `dynamic client` 读，避免引入新依赖。

**降级**：没有 metrics-server 时，`cpu_percent/mem_percent` 返回 `null`，前端显示"未采集（点此安装）"，**不能显示 0%**——0% 会被误读成"空闲"。

**可选增强**：有 Prometheus 时，指标改走 PromQL，能看历史曲线（rate/irate + 5 分钟窗口）。这一层设计成 `MetricsProvider` 接口，两个实现，配置里切换：

```go
type MetricsProvider interface {
    PodUsage(ctx, ns, pod string) (Usage, error)
    Range(ctx, query string, from, to time.Time) ([]Point, error)
}
```

---

## 5. Pod 终端

- 后端：`client-go/tools/remotecommand` 的 `NewSPDYExecutor`，gin 的 `c.Writer` 升级成 WebSocket，双向 pipe。
- 前端：`xterm.js` + `xterm-addon-fit`，只在抽屉打开时连接，关闭即断开。
- 安全红线（缺一不可）：
  1. **只在 Pod 详情抽屉里开放**，不提供"任意容器任意命令"的独立入口
  2. 会话**硬超时 10 分钟**，无操作 3 分钟断开
  3. 命令**全量落审计**（`task_events`，含发起人、集群、Pod、命令全文）
  4. 默认 shell：优先 `/bin/sh`；镜像里没有 shell 时明确提示"该镜像无 shell，可用日志/事件排查"
  5. 只允许集群里 `IsActive` 且 `Enabled` 的集群；生产集群可配置"终端禁用"开关
- 不做的事：不提供文件上传下载、不提供端口转发（这一轮明确排除，理由：攻击面扩大）。

---

## 6. 日志

- `Follow` 用 `Stream(ctx, &PodLogOptions{Follow: true})`，前端 SSE 渲染，滚动到底部自动跟随。
- 必备开关：`tailLines`（100/500/2000）、`previous`（看崩溃前的日志，**排查 CrashLoopBackOff 的关键**）、容器切换、时间戳、关键字高亮。
- 限流：单次最多 2MB 缓冲，超出提示"请用小马取更多"。
- 脱敏：对 `Authorization: Bearer xxx`、`password=` 这类模式做正则替换（服务端做，前端信任）。

---

## 7. 快速接入小马（本方案的核心）

### 7.1 统一上下文包 `DiagnosisContext`

这是**一次设计、多处复用**的关键：不只是集群页，部署失败、网关 5xx、任务超时都应该用它。

```json
{
  "source": "k8s_workload",           // k8s_workload | k8s_pod | deploy_task | gateway | manual
  "cluster": {"id": 1, "name": "kind-zebra", "api_server": "https://..."},
  "namespace": "default",
  "workload": {"name": "zebra-demo", "kind": "Deployment", "ready": "0/2", "issues": ["1 个 Pod CrashLoopBackOff"]},
  "pod": {"name": "zebra-demo-5f54bd4757-xsltz", "restarts": 7, "container": "app", "last_exit_code": 1},
  "metrics": {"cpu_percent": 3.2, "mem_percent": 91.5, "node": "zebra-control-plane"},
  "events": [{"time": "...", "reason": "BackOff", "message": "Back-off restarting failed container"}],
  "log_tail": "（最近 200 行，服务端已脱敏、截断）",
  "recent_deploys": [{"task_id": 52, "status": "FAILED", "image": "registry:5000/zebra/demo:1.4.2", "operator": "admin"}],
  "trace_id": "diag-20261109-0115-a7f3"
}
```

三条约束：

- **服务端组装，不由前端拼**：前端只传 `source + 定位信息`（cluster_id / namespace / workload / pod / task_id），后端统一抓事件、日志尾、指标、最近部署。理由：前端拼容易漏、容易过期，而且这套上下文部署页也要用。
- **体积上限**：日志尾 ≤ 8KB，事件 ≤ 20 条，超出截断并在包内标注 `truncated: true`。
- **可复现**：`trace_id` 落库，小马的结论和当时的上下文能对上，事后可复核。

### 7.2 前端一键调用

现有 `/assistant/chat` 已经支持 `page_ctx`，扩展即可，不改协议：

```ts
// store/xiaoma.ts 增加（当前只有 open/toggle）
diagnose: (ctx: {source: string; cluster_id?: number; namespace?: string;
                 workload?: string; pod?: string; task_id?: number; question?: string}) => void
```

```tsx
// 任意页面
<Button icon={<RobotOutlined />} onClick={() => xiaoma.diagnose({
  source: 'k8s_pod', cluster_id: 1, namespace: 'default',
  workload: 'zebra-demo', pod: 'zebra-demo-5f54bd4757-xsltz'
})}>让小马诊断</Button>
```

抽屉打开后**自动发送**一条标准问法（用户可改）：

> 「这个 Pod 一直 CrashLoopBackOff，帮我定位原因。先看事件和上一次容器的日志，再给结论。」

### 7.3 小马这一侧要加的工具（只读，先上这三个）

| 工具 | 作用 | 风险 |
|---|---|---|
| `k8s_get_workload` | 取工作负载状态、条件、期望/实际副本 | read |
| `k8s_get_pod_events` | 取 Pod 事件（含 OOMKilled、BackOff、FailedMount） | read |
| `k8s_get_pod_logs` | 取日志（支持 previous、tail） | read |

这三个**都只读**，走 Gateway 的 on-behalf-of JWT + RBAC，不需要审批。写操作（重启/回滚/扩容）继续走现有的「dry-run + 审批 + Verify + 回滚声明」链路。

### 7.4 输出形态：诊断卡而不是一段话

小马返回结构化结论，前端渲染成卡片，而不是让人在聊天里翻：

```
┌ 诊断结论 ─────────────────────────────── 置信度 高 ┐
│ 症状：zebra-demo 2 个副本只有 0 就绪，Pod 重启 7 次   │
│ 证据：                                                │
│  · BackOff: Back-off restarting failed container      │
│  · 上次退出码 1，日志末尾 "dial tcp 10.96.0.10:53"    │
│  · 内存使用 91.5%（limit 512Mi）                      │
│ 判断：容器启动时连不上 DNS，重试耗尽后退出            │
│ 建议：                                                │
│  ① 检查 CoreDNS（点此查看）        [只读]            │
│  ② 提高启动探针 initialDelay 30s   [需审批]          │
│  ③ 回滚到任务 #48 的镜像版本       [需审批]          │
└──────────────────────────────────────────────────────┘
```

要点：
- **每条建议都带"证据"**，没有证据的猜测不出现（这是小马区别于通用模型的地方）。
- 建议里的动作是**可点击的对象**，点"需审批"的走审批单，避免"看完还得自己去别的页面操作"。

### 7.5 闭环：从诊断到动作

```
诊断卡 → 点建议 → 生成 dry-run 预览（会重启哪个资源、影响几个 Pod）
       → 走审批（一次请求一次审批，沿用现有规则）
       → 执行 → Verify（复用部署健康检查那套）
       → 结果回写诊断卡（成功/失败 + 新的状态快照）
```

这是"提高排查效率"的真正含义：**不是让小马多说几句，是让小马把最后一步也接上。**

---

## 8. 权限与审计

| 项 | 规则 |
|---|---|
| 读（列表/详情/日志/事件） | 按 RBAC 资源权限放行 |
| 终端 exec | 独立权限点 `k8s:exec`，默认只给管理员；每次会话落审计 |
| 写（重启/扩缩/回滚） | `k8s:write` + 审批 + dry-run |
| 小马诊断 | 用**发起人**的权限求交集，不放大；上下文包落库（含 trace_id） |
| 审计查询 | 集群页加「操作记录」子页，能按人/资源/时间查 |

---

## 9. 分期落地（每期都能独立验收）

| 期 | 内容 | 验收标准 | 估时 |
|---|---|---|---|
| **P0** | 工作负载列表 + 详情 + 副本/状态 + 安装 metrics-server + 指标展示 | 能在一屏看到"哪个服务不健康"；指标缺失时明确显示"未采集" | 3 天 |
| **P1** | Pod 列表 + Pod 详情 + 事件 + 日志（含 previous） | CrashLoopBackOff 的 Pod 能在页面上定位到原因，不用开终端 | 3 天 |
| **P2** | 终端 exec + 审计 + 超时 | 能进容器看文件/跑命令，审计里能查到命令全文 | 3 天 |
| **P3** | 诊断上下文包 + 小马一键诊断 + 诊断卡 | 任意一层点"让小马诊断"，30 秒内出带证据的结论 | 4 天 |
| **P4** | 诊断卡动作闭环（dry-run + 审批 + Verify） | 从"发现"到"修好"不离开这个页面 | 4 天 |

合计约 17 人日。P0+P1 已经能解决 80% 的日常排查（"我的服务为什么挂了"）。

---

## 10. 风险与取舍

| 风险 | 说明 | 对策 |
|---|---|---|
| metrics-server 在生产常被替换成 Prometheus | 两套数据源 | 抽象 `MetricsProvider`，先做 metrics-server，Prometheus 作为第二实现 |
| exec 是最高危入口 | 等于给了容器内 shell | 独立权限点 + 硬超时 + 全量审计 + 生产可关 |
| 日志量大时打爆浏览器 | 大日志 Pod 常见 | 服务端截断 + 前端虚拟滚动 + "用小马取更多" |
| 小马上下文包失真 | 抓的是某一瞬间 | 包内带时间戳与 trace_id，结论标注"基于 HH:MM:SS 快照" |
| 小马给错建议 | 模型幻觉 | 只允许基于工具返回的事实下结论；建议必须引用证据；写操作一律 dry-run |

**明确不做**：端口转发、文件上传/下载、多集群批量 exec、日志全文检索（那是 ELK/Loki 的活）。

---

## 11. 和现有系统的衔接

- **部署系统**：工作负载列表里的"最近变更"直接关联 `deploy_tasks`，点进去能看那次发布的改动内容与回滚记录。
- **健康检查**：部署后的健康检查逻辑（`deploy_health.go`）已经在按 Pod 判定成败，这里的"异常摘要"复用同一套判定，避免两处标准不一致。
- **审批**：不新造轮子，复用现有审批单与 `system(auto-rollback)` 的 operator 约定。
- **小马**：`/assistant/chat` 的 `page_ctx` 从"只传 path"扩成"传上下文包引用"，协议向后兼容。
