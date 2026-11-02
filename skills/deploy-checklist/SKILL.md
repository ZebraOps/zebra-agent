---
name: deploy-checklist
version: 1.0.0
description: Use when asked to deploy, release, or roll back an application on this platform.
---

# 发布与回滚检查清单

## 发布前
1. `cicd_repos.list` 确认仓库存在、分支正确。
2. `cicd_applications.list_applications` 确认应用与监听端口。
3. `cicd_environments.list` 确认目标环境存在（本地目前是空的，空就说明没配环境）。

## 发布
- 发布是写操作：**只产出建议与影响面，不直接执行**。
- 必须说明：改哪个应用、哪个环境、镜像 tag、回滚方式（上一个 tag 是什么）。

## 回滚
- 回滚同样是写操作，必须带审批单。
- 说明回滚后如何验证：健康检查 URL 返回 200、错误率回落。
