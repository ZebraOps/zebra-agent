---
name: host-disk-memory-guard
version: 1.0.0
description: 宿主机磁盘剩余低于 10%（DiskLow）、内存高于 92%（HostMemoryHigh）或容器反复重启（ContainerRestarting）时的取证与清理指导。
---

# 主机磁盘、内存高水位与容器重启排障规程

## 适用场景
收到 `DiskLow`、`HostMemoryHigh`、`ContainerRestarting` 或节点资源告警。

## 标准排查步骤
1. **核实信号与翻转历史**：调用 `alert_alerts.list` 与 `alert_noise.list`，区分瞬时毛刺与持续恶化。
2. **核查维护清理任务状态**：调用 `job_jobs.list` 检查 `alert.prune-daily`、`jobruns.prune-daily`、`approvals.prune-daily` 等生命周期清理任务最近一次执行是否成功。
3. **核查主机与集群工作负载配额**：调用 `cicd_linux_machines.list` 或 `cicd_k8s_workloads.get_workloads` 查看高内存/频繁重启实例。
4. **受控清理原则**：严禁盲目删除数据卷或业务日志；若需手工触发 TTL 清理编排或调整副本配额，必须经 `dry_run=true` 说明影响范围后交由人工审批。
