# ZebraOps 监控栈（VictoriaMetrics + Grafana + vmalert → ZebraAlert）

对标 `docs/MONITORING-PLAN.md` 的四期完整落地：指标采集 + 时序存储 + Grafana 面板即代码 + vmalert 告警与 SLO 燃烧率规则 → ZebraAlert 统一降噪与值班路由。

```text
windows_exporter（宿主机原生 exe，127.0.0.1:9182）
docker-exporter / postgres-exporter / redis-exporter
8 个平台服务 /metrics（gateway 4121、rbac 4122、cicd 4123、rag 4124、agent-api 4125、xiaoma 4126、alert 4127、job 4128）
        │  共 12 个采集目标，全部由 VictoriaMetrics 内置 promscrape 每 15s 抓取
        ▼
VictoriaMetrics :8428（保留 90 天） ──► Grafana :3000（22 块面板已 provision）
        │
        ▼
vmalert :8880（17 条告警 + 3 条 SLO recording）──► alert-shim :9094 ──► ZebraAlert :4127
```

## 启动 / 停止

```bash
# 1) 宿主机指标（Windows 原生；官方镜像只有 Windows 容器版，和 Linux 容器不能混跑）
deploy/monitoring/bin/windows_exporter.exe \
    --web.listen-address=127.0.0.1:9182 \
    --collectors.enabled="cpu,cs,logical_disk,memory,net,os,system"

# 2) 监控栈容器（VM + Grafana + vmalert + alert-shim + docker/postgres/redis exporter）
#    必须带 --env-file deploy/.env，否则 PG/Redis exporter 口令为空会报认证失败
docker compose -p zebramon -f deploy/monitoring/docker-compose.monitoring.yml --env-file deploy/.env up -d
```

- Grafana：<http://127.0.0.1:3000>，`admin` / `${GF_PASSWORD:-demo-grafana-pass}`
- VictoriaMetrics：<http://127.0.0.1:8428>（查询用 `/api/v1/query?query=...`）
- 宿主机侧端口只绑 `127.0.0.1`：指标里有内部拓扑，不直接对外。

## 目录

| 文件 | 作用 |
|---|---|
| `docker-compose.monitoring.yml` | VM + Grafana + vmalert + alert-shim + docker/postgres/redis exporter（项目名 `zebramon`） |
| `vm/scrape.yml` | 抓取目标清单（12 个 target：宿主机、容器、8 个平台服务、PG、Redis） |
| `vmalert/rules.yml` | 20 条规则（`zebraops-infra` 15 条 + `zebraops-slo` 5 条：共 17 条 alerting + 3 条 SLO recording） |
| `alert_shim.py` | 将 vmalert 发出的 Alertmanager v2 数组包装为 `{"alerts":[...]}` 并按 `endsAt` 判定 `resolved` 推给 ZebraAlert |
| `docker_exporter.py` | 读 Docker Engine API 出容器状态/内存/CPU/重启次数（cAdvisor 在 Docker Desktop LinuxKit VM 上读不到真实 cgroup） |
| `grafana/provisioning/**` | 数据源 + 面板目录（面板即代码，文件变更 30 秒内自动生效） |
| `grafana/dashboards/zebraops-overview.json` | 平台总览（22 块面板）：服务 up / QPS / 5xx 比例 / p95 / SLO 燃烧率 / 宿主机资源 / 容器内存 Top10 / 业务与 RAG 指标 |

## 告警链路

```text
vmalert :8880  ──POST /api/v2/alerts（Alertmanager 数组）──►  alert-shim :9094
      │                                                          │ 包成 {"alerts":[...]} + 判断 resolved
      │ 规则：vmalert/rules.yml（17 告警 + 3 记录 = 20 条）        ▼
      └── datasource ──► VictoriaMetrics        ZebraAlert /alert/api/ingest/alertmanager?source=vmalert
                                                          去重 / 抑制 / 分级 / 通知路由 / 值班 / 事件
```

**严重级词表必须用 ZebraAlert 的词**：`critical`→P0、`warning`→P1、其余→P2。
ZebraAlert 没有 P3 —— 写 `severity: P1` 虽然能映射到 P1，但写 `P3` 会被静默归成 P2。
规则里统一用 `warning`（P1）/ `info`（P2）。

**恢复信号**：vmalert 按 Alertmanager v2 发数组，alert 里没有 `status` 字段；
shim 用 `endsAt` 判断（`0001-01-01` = 还在 firing，真实过期时间 = resolved）。
不做这一步，告警在 ZebraAlert 里永远不收敛。

**基础设施与数据库基础告警**（`vmalert/rules.yml`）：CollectorDown / ServiceDown / HighErrorRate /
HighLatency / ContainerRestarting / HostMemoryHigh / DiskLow / PostgresDown /
PostgresConnectionsHigh / RedisDown（叠加三期、四期的业务与 SLO 规则后共 17 条告警 + 3 条记录规则）。

**依赖 exporter**：postgres-exporter（连 `zebra-pg`，网络 `zebraops-infra_default`）与
redis-exporter（连 `zebra-redis7`）。起包时必须带 `--env-file deploy/.env`，否则 PG/Redis
口令为空 → `password authentication failed`。

## 业务指标（三期）

| 指标 | 来源 | 用处 |
|---|---|---|
| `zebra_cicd_deploy_tasks_total{status,env_id}` | CICD `applyTaskStatus` 到终态时记 | 发布失败率、发布量面板/规则 |
| `zebra_cicd_deploy_task_duration_seconds{status}` | 同上（StartedAt→FinishedAt） | 发布耗时 |
| `zebra_alert_ingest_total{source_kind,action}` | ZebraAlert `signals.process_alerts` | 告警接入速率、停滞告警 |

**为什么发布指标不能从 HTTP 指标推**：发布是异步任务，接口 200 只代表建单成功；
失败率只能从任务终态（SUCCESS/FAILED）算。

SLO 口径（当前面板实现）：
- 入口可用性 = 1 − 5xx 比例（5 分钟桶；月目标 99.9%）
- 发布成功率（1h 滚动）= SUCCESS / (SUCCESS + FAILED)（月目标 95%）
- 规则 `DeployFailureRate`：1h 失败率 >30% 且总次数 ≥3 → P2
- 规则 `AlertIngestStalled`：30m 无告警接入 → P2

## 四期：RAG 质量 / 验证覆盖 / SLO 燃烧率

| 指标 | 来源 |
|---|---|
| `zebra_rag_query_total{result=answered\|refused\|context}` | RAG pipeline 三条返回路径 |
| `zebra_rag_query_duration_seconds{result}` | 同上（含检索 + 生成） |
| `zebra_rag_top_score`（Histogram） | 检索最高相似度（0~1），看阈值是否合适 |
| `zebra_verify_rules{category}` / `zebra_verify_rules_total` | `deploy/scripts/push-monitor-metrics.py` 每日定时（如 08:10 cron / 计划任务）推送 |

**SLO 记录规则**（vmalert `zebraops-slo` 组，结果 remoteWrite 回 VM）：

- `slo:gateway_availability:ratio_5m` —— 1 − 5xx 比例
- `slo:gateway_error_budget_burn_1h` —— 1h 5xx 比例 / 0.001（预算允许比例）
- `slo:deploy_success_ratio_1h` —— SUCCESS / (SUCCESS+FAILED)

告警：`ErrorBudgetBurnFast`（燃烧率 >14.4 持续 5m，P1）、`ErrorBudgetBurnSlow`（>6 持续 30m，P2）、
`RagRefusalSpike`（1h 拒答率 >50% 且 ≥5 次）、`RagSlow`（p95 >15s）、`VerifyCoverageDrop`（live 数比 7 天最高低 10%）。

**VM 的 `-search.latencyOffset` 默认 30s**：指标推上去后要等约 30 秒才查得到，这是 VM 的
设计（避免看到不完整的数据），不是推送失败——排查时别误判。

## 验证过的口径（2026-12-15）

- `up{job="zebra-services"}` = 8（8 个服务全在）
- 网关指标：`zebra_gateway_http_requests_total{method,route,status}`、`zebra_gateway_http_request_duration_seconds_*`、转发类 `zebra_gateway_proxy_requests_total{method,group,status}`
- CICD 指标：`zebra_cicd_http_requests_total` / `zebra_cicd_http_request_duration_seconds_*`
- 容器指标：`container_state{name,state}`、`container_memory_bytes{name}`、`container_cpu_percent{name}`、`container_restart_total{name}`

## 标签约定（重要）

`route` 一律是**路由模板**（`/api/deploys/:id`），不是真实路径 `…/123`。
带 ID 的路径当标签会让时间序列数量随业务数据无限增长，几周就能把 VM 的存储和查询拖垮。
网关的转发请求没有模板（任意路径匹配），取**路径第一段**（`/rbac/*`）作 `group`。

## 已知边界

- `windows_exporter` 是宿主机原生进程，不在容器里；关机重启后需重新拉起（或自行注册为 Windows 服务）。
- Kubernetes 集群内部指标（kube-state-metrics / kubelet）尚未接入本机监控栈（演练用 kind 集群按需启停，常驻监控只盯宿主机与平台核心栈）。
- Docker Engine 自身的 daemon metrics（镜像构建、容器生命周期）默认未开：需要在 Docker Desktop 的 `daemon.json` 加 `metrics-addr` 并重启 Docker，会中断全部容器，按需开启。
