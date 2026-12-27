---
name: pg-redis-saturation
version: 1.0.0
description: PostgreSQL 连接数超过 80%（PostgresConnectionsHigh）、数据库不可达或 Redis 异步发布队列积压时的排查顺序。
---

# PostgreSQL 与 Redis 容量/连接排障规程

## 适用场景
收到 `PostgresConnectionsHigh`、`PostgresDown`、`RedisDown` 或发布队列长时间停在 `PENDING`。

## 标准排查步骤
1. **确认活跃告警与波及范围**：调用 `alert_alerts.list` 确认是单库连接飙升还是实例级不可达，并查看拓扑波及的上游微服务。
2. **排查并发批量任务或跑批风暴**：调用 `job_jobs.list` 查看是否有耗时过长或高频重试的定时任务占满连接，调用 `cicd_deploys.list_deploys` 查看是否有大批量并发构建。
3. **检索知识库应急 SOP**：调用 `rag_query` 检索连接池限流与空闲事务清理规范。
4. **输出结论**：按「当前水位 → 占连来源 → 受控缓解步骤」输出；涉及暂停跑批任务时必须先 `dry_run=true` 并等待人工批准。
