---
name: post-deploy-rollback-guard
version: 1.0.0
description: 发布任务完成后观察窗内触发 P0/P1 告警，或发布失败（DeployFailureRate）时的版本快照比对与回滚审批流程。
---

# 发布后观察窗异常与受控回滚规程

## 适用场景
发布任务处于「观察期告警」、收到 `DeployFailureRate` 或发版后业务探针失败。

## 标准排查步骤
1. **核对发布单与上一成功基线**：调用 `cicd_deploys.get_one` 与 `cicd_deploys.get_previous-success` 获取本次镜像 Tag、状态说明与上一稳定版本。
2. **核对事件流与构建日志**：调用 `cicd_deploys.get_events`（必要时 `get_logs`）定位失败卡在构建、镜像推送还是 K8s 滚动健康检查。
3. **联动告警确认影响**：调用 `alert_alerts.list` 确认同服务是否仍有未恢复的 `P0/P1` 告警。
4. **受控回滚**：优先检查统一审批中心是否已由观察窗守卫自动生成回滚审批单；若尚未生成，先以 `dry_run=true` 预演 `cicd_deploys.create_rollback`，由值班工程师批准执行。
