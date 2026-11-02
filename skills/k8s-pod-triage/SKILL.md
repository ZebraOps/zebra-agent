---
name: k8s-pod-triage
version: 1.0.0
description: Use when a pod is CrashLoopBackOff, restarting, or not Ready. Walks the safe read-only triage order.
---

# Pod 排障顺序（只读）

## 何时用
用户问「某个 pod 为什么一直重启 / 起不来 / 不 Ready」。

## 步骤
1. 先列 pod：`cicd_k8s.get_pods`（带 namespace），确认名字与状态。
2. 取详情：`cicd_k8s.get_one`，看 `restartCount`、`lastState.terminated.reason`、`ready` 条件。
3. 看事件：若工具面有事件接口就用；没有就直接说「事件需要 kubectl describe，当前工具面拿不到」。
4. 结论按「现象 → 最可能原因 → 建议动作」三段写。
5. 建议动作里凡是写操作（重启、删 pod、改镜像），**只给建议不执行**，等人工审批。

## 不要做
- 不要把 `ImagePullBackOff` 直接判成网络问题，先看镜像名与 tag 是否存在。
- 不要在没有 metrics 的情况下断言「内存不足」，只能说「疑似」。
