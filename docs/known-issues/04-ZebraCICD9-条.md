## ZebraCICD（9 条）

| # | 级别 | 现象 | 位置 | 证据 |
|---|---|---|---|---|
| C1 | ✅ 已修 | 高 | **镜像 tag 改写破坏带端口的 registry**：`registry:5000/zebra/api:1.0` → `registry:20241104` | `internal/service/deployService.go:582-587` `strings.Split(image,":")[0]` | 实测下发错误镜像 |
| C2 | ✅ 已修 | 高 | digest 引用被改写：`api@sha256:deadbeef` → `api@sha256:20241104` | 同上 | 非法镜像引用 |
| C3 | ✅ 已修 | 高 | Jenkins Job 参数默认值错位：`TARGET_BRANCH` 默认值=仓库 URL，`Repo_URL`=镜像 tag | `deployService.go:742` Sprintf 参数顺序 | 渲染出的 XML 可见 |
| C4 | ✅ 已修 | 中 | 模板缺 `spec.selector` → panic | `deployService.go:598` 无条件解引用 | nil pointer |
| C5 | ✅ 已修 | 中 | `envFrom` 用 `secretRef` → panic | `deployService.go:616-624` 无条件解引用 `e.ConfigMapRef` | nil pointer |
| C6 | ✅ 已修 | 低 | `GetDeploymentHandler` 缺 deployment 名前置校验（另两个 handler 都有） | `k8sApi.go:388` | 空名 → 500 而非 400 |
| C7 | ✅ 已修 | 中 | Harbor/GitLab 客户端不校验 HTTP 状态码：401/500 时返回 `err=nil, tags=[]`，把鉴权失败误报成「镜像未推送」 | `harbor.go:33`、`gitlab.go:96` | 错误语义被反转 |
| C8 | ✅ 已修 | 低 | `LoadRedisPassword` 忽略默认值，与其他 `Load*` 语义不一致 | `cicd_config.go:177` | 空串 |
| C9 | ✅ 已修 | 设计 | **没有独立状态机**：状态靠 `updateTaskStatus` 直接赋值，除 `SUCCESS` 幂等短路外无非法跳转校验 | `deployService.go` | 「非法跳转被拒」无实现可测 |

---
