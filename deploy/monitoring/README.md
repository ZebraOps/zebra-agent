# ZebraOps 监控栈（一期）

对标 `docs/MONITORING-PLAN.md` 的阶段 1：指标采集 + 存储 + 面板。

```
windows_exporter（宿主机，原生 exe，127.0.0.1:9182）
docker-exporter（读 Docker API，出容器指标）
8 个服务 /metrics（gateway 4121、cicd 4123、rbac 4122、rag 4124、agent-api 4125、xiaoma 4126、alert 4127、job 4128）
        │  全部由 VictoriaMetrics 内置的 promscrape 抓
        ▼
VictoriaMetrics  :8428（保留 90 天）   ──►   Grafana :3000（面板已 provision）
```

## 启动 / 停止

```bash
# 1) 宿主机指标（Windows 原生；官方镜像只有 Windows 容器版，和 Linux 容器不能混跑）
deploy/monitoring/bin/windows_exporter.exe \
    --web.listen-address=127.0.0.1:9182 \
    --collectors.enabled="cpu,cs,logical_disk,memory,net,os,system"

# 2) 其余三个容器
docker compose -p zebramon -f deploy/monitoring/docker-compose.monitoring.yml up -d
```

- Grafana：<http://127.0.0.1:3000>，`admin` / `${GF_PASSWORD:-demo-grafana-pass}`
- VictoriaMetrics：<http://127.0.0.1:8428>（查询用 `/api/v1/query?query=...`）
- 只绑 127.0.0.1：指标里有内部拓扑，不直接对外。

## 目录

| 文件 | 作用 |
|---|---|
| `docker-compose.monitoring.yml` | VM + Grafana + docker-exporter（项目名 `zebramon`） |
| `vm/scrape.yml` | 抓取目标清单（9 个 target） |
| `docker_exporter.py` | 读 Docker API 出容器状态/内存/CPU/重启次数（cAdvisor 在 Docker Desktop 上读不到真数据） |
| `grafana/provisioning/**` | 数据源 + 面板目录（面板即代码，文件放进来 30 秒内自动出现） |
| `grafana/dashboards/zebraops-overview.json` | 平台总览：服务 up / QPS / 5xx 比例 / p95 / 宿主机 CPU·内存·F 盘 / 容器内存 Top10 / 重启次数 |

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

- `windows_exporter` 是原生进程，不在容器里；关机后要重新起（未注册为 Windows 服务）
- 告警规则还没接（vmalert → ZebraAlert 在阶段 2）
- PG/Redis/k8s exporter 还没接（阶段 2）
- Docker Engine 自身的 metrics（镜像构建、容器生命周期）没开：需要在 Docker Desktop 的 `daemon.json` 加 `metrics-addr` 并重启 Docker，会中断全部容器，先不动
