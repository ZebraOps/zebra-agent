---
name: gateway-5xx-slo-triage
version: 1.0.0
description: 网关 5xx 比例飙升（HighErrorRate）或 SLO 错误预算快速燃烧（ErrorBudgetBurnFast >14.4x）时的只读定位与受控回滚决策流程。
---

# 网关 5xx 与 SLO 错误预算燃烧排障规程

## 适用场景
收到 `HighErrorRate`、`ErrorBudgetBurnFast`（1h 燃烧率 > 14.4x）或 `ErrorBudgetBurnSlow`（> 6x），或用户反馈接口大面积 500/502/504。

## 标准排查步骤
1. **区分平台真故障与调用方参数错误**：调用 `gateway_admin` / 查看请求日志，核查 5xx 集中在哪个路由前缀（`/rbac`、`/cicd`、`/rag`、`/alert`、`/job` 或业务路由）。
2. **核查近 6 小时关联发布变更**：调用 `cicd_deploys.list_deploys` 检查对应服务在窗口期内是否有新版本上线或观察窗告警。
3. **核查上游容器/Pod 存活**：调用 `alert_alerts.list`（`status=firing`）与 `cicd_k8s_workloads.get_workloads` 检查是否存在 `ServiceDown`、`OOMKilled` 或连接池耗尽。
4. **受控止血建议**：
   - 若确认由刚上线的新镜像引发，先走 `cicd_deploys.create_rollback` 的 `dry_run=true` 输出回滚版本快照对比，再提交人工审批单；
   - 严禁绕过审批直接回滚或停用生产网关路由。
