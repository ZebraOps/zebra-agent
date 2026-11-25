## GitLab CI：不是「必须验证身份」，是「必须不用托管 runner」（2026-11-17 解决）

之前记的「CI 被身份验证阻塞」只对了一半。核实结论：

| 事实 | 证据 |
|---|---|
| 报错 `Identity verification is required in order to run CI jobs` 只针对 **GitLab 托管的共享 runner** | 官方文档 CI debugging §373 + 实测 |
| 自建 runner 能跑，不需要手机号/信用卡 | 注册群组 runner `zebra-local-pc` → 关掉项目共享 runner → 流水线 `#3077654628` **117 passed / Job succeeded** |
| 但**必须同时关掉项目的共享 runner** | 开着时流水线在「创建阶段」就 400（不是 job 失败，是 0 job），极易误判成 runner 坏了 |
| 搭建步骤与三个坑 | `docs/CI-RUNNER.md`（含 docker.sock 挂载、镜像预打标签、requirements 缺 pgvector） |

顺带修掉一个真实缺陷：`requirements.txt` 里一直没有 `pgvector`，本机 venv 手工装过所以从没暴露，
CI 首次真跑就 `ModuleNotFoundError`。已补 `pgvector==0.5.1`。
