# ZebraOps 监控系统方案（待评审）

> 2026-12-15 起草。目标：让「平台自己 + 平台管的东西」都有人看见，并且出事时能直接接上
> 已有的 ZebraAlert（去重/静默/值班/事件/预案），不另起一套告警。

## 0. 一句话结论

**指标用 VictoriaMetrics 单机 + 一套 exporter 采集，面板用 Grafana，告警由 vmalert 算出来
统一发到 ZebraAlert 的 generic 入口。** 不引 Prometheus HA、不引 ELK、不上全链路 tracing。

## 1. 现状：已经有了什么，缺什么

已有（这部分不用再建）：

| 能力 | 在哪 |
|---|---|
| 告警接入/归一化/去重/抑制/抖动/分级 | ZebraAlert `4127` |
| 多通道推送 + 路由 + 值班表（班次轮换、换班、节假日） | ZebraAlert `/notification` |
| 事件聚合（一次故障 = 一个事件）| ZebraAlert `/alert/api/incidents` |
| 告警 → 处置预案（编排、审批、验证） | ZebraAlert + ZebraJob `4128` |
| 主动探测（HTTP/TCP 探针，连败连胜状态机） | ZebraAlert `/alert/api/probes` |
| 网关访问日志（方法/路径/状态/耗时/p95、读写分级保留） | `zebra_gateway.gateway_access_log` |
| 每日自检（17 项）+ 5xx 告警脚本 | Hermes cron |
| RAG 评测与质量看板 | ZebraRAG + ZebraAdmin |

缺的正是**指标这件事**：

- 没有任何时序指标采集与存储（服务没有 `/metrics`，只有访问日志）
- 没有主机/容器/PG/Redis/Jenkins 的资源指标
- 没有统一的仪表盘（现在看东西要翻 SQL、翻日志文件）
- 没有 SLO / 错误预算，也没有「容量还剩多少」的判断依据
- 告警对象只覆盖「平台自己的 5xx」，没有资源类、依赖类、业务类规则

## 2. 选型与理由

| 组件 | 选择 | 为什么不是别的 |
|---|---|---|
| 指标库 | **VictoriaMetrics 单机**（`v1.106`） | Prometheus 单机同样能用，但 VM 内存约为其 1/5、写入压缩好、兼容 PromQL；这台机器只剩 ~1.2GB 空闲内存（32GB 已用 31GB），省内存是硬约束 |
| 采集 | **vmagent**（或 exporter 直写 VM） | 指标源 < 30 个，用 vmagent 的 static config 够；不需要服务发现 |
| 规则评估 | **vmalert** | 和 VM 一套，规则用 PromQL，命中即 `POST /alert/api/ingest/generic` —— **告警的降噪/值班/事件全部复用 ZebraAlert，不装 Alertmanager 的第二套路由** |
| 面板 | **Grafana**（`11.x`，provisioning 走文件） | 面板即代码，跑在容器里，数据源指向 VM；不需要手工建数据源 |
| 日志 | **先不引 Loki** | 网关访问日志已在 PG（有查询页），业务日志量小且按天轮转文件；等真需要全文检索再上 |
| 链路 | **不上 Jaeger/Tempo** | 现在只有 8 个服务、同步调用为主，流量模型的最后一步才需要；先把 RED 指标做对 |

## 3. 采集对象（一期清单）

| 对象 | 采集器 | 关键指标 |
|---|---|---|
| 宿主机（Win11） | `windows_exporter`（容器化，host 网络） | CPU、内存、磁盘剩余/IO、网卡、服务状态 |
| 所有 Docker 容器（22 个） | `cAdvisor` | 每容器 CPU/内存/重启次数/磁盘 |
| ZebraGateway `4121` | **服务自身 `/metrics`**（新增） | 请求量、4xx/5xx 比例、p50/p95/p99、按路由、按上游 |
| ZebraCICD `4123` | `/metrics`（新增） | 发布任务数/成功失败数/耗时、K8s apply 延迟、流水线记录写入 |
| ZebraRBAC / RAG / agent_api / xiaoma / alert / job | 同（Python `prometheus_client`） | 请求量/错误/耗时、RAG 检索耗时与命中、告警接入速率、任务执行成功率与耗时 |
| PostgreSQL（`zebra-pg` + `demo-postgres`） | `postgres_exporter` | 连接数、事务提交/回滚、慢查询（>1s）、库大小、复制状态（无复制则略） |
| Redis（`demo-redis` / `zebra-redis7`） | `redis_exporter` | 内存、命中率、连接数、慢日志 |
| Jenkins `9080` | metrics 插件（已有则接） | 队列长度、构建成功率、构建耗时 |
| kind 集群 `zebra-control-plane` | `kube-state-metrics` + `node-exporter`（DaemonSet） | 节点/Pod 状态、重启、OOM、资源 requests/limits 与用量 |
| 探针（外部） | ZebraAlert 现成探针 | 已覆盖 8 个 HTTP 入口；补 TCP 5432/6379、集群 API 6443 |

> 平台已能管的对象（K8s 集群 / Linux 节点 / Git 仓库 / 镜像仓库）本来就是「被管对象」，
> 它们的指标一并作为监控目标；监控系统**不应依赖被管对象存活**（采集器自己挂了要看得到）。

## 4. 架构与数据流

```
 exporters（host/容器/PG/Redis/k8s/服务 /metrics）
        │ scrape
        ▼
   vmagent ──► VictoriaMetrics（单机，含 1 个月原始 + 1 年降采样）
                    │
                    ├──► Grafana（面板）
                    │
                    └──► vmalert（PromQL 规则）
                             │ 命中 → HTTP POST
                             ▼
                 ZebraAlert /alert/api/ingest/generic
                             │  去重 → 抑制 → 抖动 → 分级 → 路由 → 值班
                             ▼
                  飞书群 / 值班人；P0 可点火 ZebraJob 预案
```

关键取舍：**告警只有一条通路。** 不走「vmalert → Alertmanager → 飞书」的第二条路径，
否则同一条规则会在两个地方值班、两处静默、两份记录。Alertmanager 的能力（分组、抑制、
静默）ZebraAlert 已经有了，再装一遍就是双份噪声源。

## 5. 告警规则（首批 12 条，全部走 ZebraAlert）

| 规则 | 条件 | 级别 |
|---|---|---|
| 服务无响应 | `up == 0` 持续 2m | P1 |
| 5xx 比例 | 5m 内 5xx / 总请求 > 5% 且 > 10 次（来源：gateway_access_log 指标化）| P1 |
| 延迟 | p95 > 1s 持续 10m | P2 |
| 容器反复重启 | `rate(container_restart_total[15m]) > 0` | P2 |
| 内存 | `container_memory_working_set_bytes / limit > 0.9` | P2 |
| 磁盘 | 根盘剩余 < 10% 或 < 5GB | P2 |
| PG 连接池 | `pg_stat_activity_count / max_connections > 0.8` | P2 |
| 慢查询 | 1s 以上语句数突增 | P3 |
| 发布失败率 | 近 1 小时失败率 > 30%（且 >= 3 次）| P2 |
| 验证覆盖率下降 | 真实跑通条数环比下降 | P3 |
| 告警接入停滞 | 30m 内 `alert_ingest_total` 为 0（上游断了没人发现）| P2 |
| 采集自身健康 | VM 不可写 / 采集目标 down > 5m | P2 |

标签约定（否则接不进 ZebraAlert 的实体模型）：每条带 `service`、`environment`、`severity`
（P0–P3）、`entity_kind`、`entity_id`，`signal_kind=metric`。规则里写死 `service`，
让路由/值班能命中——没有 `service` 的告警不聚合事件（见 skill `zebraops-alert-and-jobs`）。

## 6. 仪表盘（4 张起步）

1. **平台总览**（一屏看全局）：服务 up 数、5xx 比例、p95、发布成败、告警在响条数、错误预算剩余
2. **服务 RED**（按服务/路由下钻）：请求量、错误率、延迟分位；含上游延迟
3. **资源**：宿主机 CPU/内存/磁盘 IO、容器 Top 10 内存/CPU、PG/Redis、k8s 节点与 Pod
4. **流水线 & 告警质量**：发布队列/耗时/失败原因、验证覆盖率趋势；告警 A/R、MTTA/MTTR、误报率

## 7. SLO（2 个，先做能算清楚的两个）

| SLO | 口径 | 目标 |
|---|---|---|
| 平台入口可用性 | 网关 5xx 之外的请求占比（按 5 分钟桶）| 99.9%/月 |
| 发布成功率 | 成功任务 / 全部结束任务（不含取消）| 95%/月 |

错误预算告警走 P3（不打扰值班，只在摘要里提醒），并写到总览页。

## 8. 与 ZebraOps 的集成（这才是和买一套 Prometheus 的差别）

- **小马能查指标**：把「查指标」做成 MCP 只读工具（`metrics_query`：PromQL + 时间窗口），
  小马排障时先看 p95/错误率再猜原因；查询要限范围（只读、限窗口），结果落 trace。
- **事件自动关联**：ZebraAlert 已有 `related_changes`（发布变更关联），指标告警带上 `service`
  后能自动挂到对应事件，值班看到的是「发布 + 指标 + 告警」三合一。
- **公告警自动解释**：P0/P1 进事件后，小马按事件成员生成一页「现象 + 相关变更 + 影响面」，
  **只读不写**，定位结论仍由人确认。
- **自检项**：`daily-check.py` 加一条「监控数据新鲜度」——VM 最近样本 < 2m，否则算失败。

## 9. 资源与风险

实测：**32 GB 内存只剩约 1.2 GB 空闲**；F 盘剩 95 GB。监控栈预算：

| 组件 | 内存预算 |
|---|---|
| VictoriaMetrics | ~250 MB |
| vmagent + vmalert | ~60 MB |
| Grafana | ~150 MB |
| cAdvisor + windows_exporter + PG/Redis exporter | ~150 MB |
| kube-state-metrics + node-exporter（kind 内） | ~150 MB |
| **合计** | **~750 MB** |

也就是说**先腾内存**，否则监控一上就 OOM 掉别的服务。建议：
- `docker compose -p zebrademo down`（演示栈 13 个容器约 700MB）——不用演示时停
- Jenkins 542MB：不用时停（`docker stop zebra-jenkins`），要用再起
- 顺带：监控栈自带内存告警，别等 OOM 才知道

另两个风险：
1. **`/metrics` 端点必须在网关后面鉴权或只绑 127.0.0.1**——现在 `GET :4121/metrics` 返回 401，
   新加的指标端点不要给未授权访问（内部采集走 127.0.0.1 / 内网 only）
2. **指标基数**：路由带 ID（`/applications/123`）直接打标签会爆基数，必须归一化成模板
   （`/applications/:id`），并且禁止把用户输入、trace_id 当标签

## 10. 落地顺序（每阶段都能单独验收）

**阶段 1 · 观察力（1 天）**：VM + Grafana 起来；`windows_exporter` + cAdvisor；
服务 `/metrics` 加网关 `/metrics`（RED 指标）；一张「平台总览」。验收：能在 Grafana 看到
网关 p95 与容器内存，且 `up` 覆盖 8 个服务。

**阶段 2 · 依赖与规则（1 天）**：postgres/redis/k8s exporter；vmalert 上 12 条规则，
接入 ZebraAlert（先 `kind=log` 通道验证路由，再接飞书）；验收：人为停一个 demo 容器，
告警进 ZebraAlert、事件生成、值班人收到且只收到 1 条。

**阶段 3 · 业务指标与 SLO（1 天）**：CICD 发布指标、RAG 质量、告警质量面板；SLO 与错误预算；
验收：报错率/发布失败率/验证覆盖率能在一张图上；SLO 能算出当前预算剩余。

**阶段 4 · 智能（0.5 天）**：`metrics_query` MCP 工具给小马；事件自动附指标摘要；
daily-check 加监控新鲜度检查。

## 11. 明确不做（先）

- 不做 ELK/Loki 全文检索（日志量不支持）
- 不做全链路 tracing（服务数少、同步调用为主；等有多跳依赖再说）
- 不做 Prometheus 联邦/多副本（单机 + 定期备份 `vmbackup` 到 `F:/backups`）
- 不做自定义指标除 HPA 之外的新造类型（平台侧）
- 不用 Alertmanager 第二套路由（就用 ZebraAlert）

## 12. 要你定的三件事

1. **先腾内存还是先上监控**：按 §9，演示栈和 Jenkins 至少要停一个，否则 750MB 挤不出来
2. **Grafana 给谁看**：只看本机（`127.0.0.1:3000`），还是走网关加权限点给团队看
3. **告警级别口径**：上表 12 条的 P 级是否按此执行；P2 是否进即时推送（现在规则是 P2 只进摘要）
