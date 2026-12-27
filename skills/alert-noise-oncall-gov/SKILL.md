---
name: alert-noise-oncall-gov
version: 1.0.0
description: 抖动告警刷屏治理、有期限静默草案评估、通知路由核对与当前值班人（On-Call）查询流程。
---

# 告警降噪、静默与值班治理规程

## 适用场景
用户询问「今天谁值班」「哪些告警最吵」「帮我静默某条抖动告警」或收到 `ApprovalOverdue`。

## 标准排查步骤
1. **噪声量化评估**：调用 `alert_noise.list` 获取近 24 小时状态翻转次数（`total_flips`）最高的规则，结合 `alert_alerts.silence_draft` 先试算命中面。
2. **值班与路由核实**：调用 `alert_oncall.list_oncall`、`alert_oncall.calendar` 与 `alert_routes.list` 核实当前班次值班人及 P0/P1 通知去向。
3. **静默与确认边界**：
   - 明确告知用户：**确认（ack）= 有人接手处理**，**静默（silence）= 仅暂停外部推送但仍入库**；
   - 发起静默写操作必须设置明确时长（如 60 分钟）与原因，先 `dry_run=true` 预演后提交人工审批。
