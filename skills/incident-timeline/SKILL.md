---
name: incident-timeline
version: 1.0.0
description: Use when asked why an incident is stuck, or to summarize an incident's history.
---

# 事件复盘与卡点定位

## 何时用
「事件 #N 为什么卡着」「这条事件走到哪一步了」。

## 步骤
1. `incident_list`（state=all）找到该事件，确认当前状态。
2. 读时间线（工具或页面）：每步的 from→to、actor、note。
3. 按状态给结论：
   - 停在 `observe`：症状没采集全，缺客观数据。
   - 停在 `hypothesize`：没写假设。
   - 停在 `plan`：没写方案，或方案没绑审批单。
   - 停在 `awaiting_approval`：**等人批**，这是正常的等待态，不要催 agent。
   - 停在 `acting`：执行记录没回填。
   - 停在 `verifying`：缺验证结果。
4. 输出「卡在哪 + 缺什么 + 下一步谁来做」。
