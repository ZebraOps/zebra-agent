# 测试与验收说明

> 这份文档回答三个问题：**现在有什么测试**、**怎么跑**、**新功能该补哪一层**。
> 原则：能自动断言的不靠人眼；有副作用的测试默认不跑，必须显式开。

---

## 1. 分层与覆盖

| 层 | 内容 | 入口 | 需要栈运行 | 有副作用 | 耗时 |
|---|---|---|---|---|---|
| L1 静态 | 前端类型、组件权限登记、antd 间距 | `npm run build`（Admin 仓库） | 否 | 否 | ~30s |
| L2 单元 | Go 单测（CICD / Gateway）、Python 单测（RBAC） | `go test ./...` / `pytest` | 否 | 否 | 20–50s |
| L3 一致性 | 系统地图与代码一致 | `gen-system-map.py --check` | **是**（读 RBAC + gin 路由） | 否 | ~2s |
| L3 权限 | 21 条接口 × 4 角色 + 界面菜单/按钮 | `verify-perm-all.py [--no-ui]` | **是** | 否（临时用户用完即删） | 8–40s |
| L4 E2E 只读 | 任务详情 / 工作负载日志 / 操作审计 | `e2e-smoke.py` | **是** | 否 | ~35s |
| L4 E2E 写入 | 发布 → 回滚 | `e2e-publish.py` | **是** | **是**（真部署到开发环境） | ~40s |
| L4 E2E 失败 | 构建失败 / 健康检查失败 | `e2e-publish-fail.py` | **是** | **是**（临时改配置，自动还原） | ~90s |

一键入口：

```bash
python deploy/scripts/check-all.py              # L1 + L2 + L3（默认）
python deploy/scripts/check-all.py --ui         # + 权限界面断言
python deploy/scripts/check-all.py --e2e        # + 三条只读 E2E
python deploy/scripts/check-all.py --publish    # + 发布→回滚（有副作用）
python deploy/scripts/check-all.py --publish-fail  # + 失败路径（有副作用）
```

---

## 2. CI 里的划分

| 放在哪 | 跑什么 | 触发 |
|---|---|---|
| ZebraAdmin 的 `.gitlab-ci.yml` | 组件登记、antd 间距、tsc、build | 每次 push |
| ZebraCICD / Gateway / RBAC 的 CI | 各自的 `go test` / `pytest` | 每次 push |
| ZebraAgent 的定时流水线（需要 docker + 本地栈） | 系统地图一致性、权限矩阵、E2E | 每天 / 手动 |

**为什么权限矩阵和系统地图不进各仓的 push 流水线**：它们要读运行中的 RBAC 与 gin 路由表，
纯静态 runner 拿不到。硬塞进去只能造假数据，反而不可信。

---

## 3. 新功能该补什么

| 改动类型 | 必须补 |
|---|---|
| 新增接口 | 系统地图跑一遍（`--write` 后提交）+ 权限矩阵加一行期望 |
| 新增按钮 | `staticComponents.ts` 登记（构建会强制检查） |
| 新增高危动作 | 能力清单（`/api/authz/capabilities`）+ 审计埋点 + 权限矩阵 DENY 断言 |
| 改状态机 / 发布链路 | `e2e-publish.py` 或 `e2e-publish-fail.py` 跑一遍 |
| 改前端交互 | `e2e-smoke.py` 加一条断言（失败会截图） |

---

## 4. 失败怎么查

| 现象 | 先看 |
|---|---|
| 权限矩阵某项 ❌ | 是「该拒没拒」还是「该放没放」；DENY 期望只认 403，其它状态码都算通过 |
| 界面断言 ❌ | `%TEMP%/zebra-e2e/*.png` 截图；多半是菜单没授权或组件没分给角色 |
| 发布 E2E 失败 | 后端在任务的 `message` 里写了具体原因（哪个 Pod、哪个路径、返回什么） |
| 系统地图不一致 | 改了路由/权限没同步：`gen-system-map.py --write` 后一起提交 |

---

## 5. 已知局限

1. **前端没有单元测试** —— `tsc` 只保类型，不保逻辑（`logAppend`、分页这类纯函数值得补）。
2. **契约测试只覆盖了基础设施域** —— 发布中心、网关管理的接口没有逐条断言。
3. **E2E 依赖固定测试对象** —— 默认 app=3 / env=2（演示应用 + 开发环境），换环境要改参数。
4. **失败路径只覆盖两种** —— 镜像拉不到、调度失败、PVC 未绑定还没测。
5. **没有历史趋势** —— 每次跑完只有当前结论，没落库做回归曲线。

## 写操作的验证规则（Verify）：静态 + 活环境两层

| 层 | 命令 | 能证明什么 |
|---|---|---|
| 静态 | `pytest tests/test_verify_coverage.py tests/test_verify_rules.py -q` | 每个写操作要么有规则、要么明确标「不可验证」；规则不悬空；断言不是空壳 |
| 活环境 | `python deploy/scripts/verify-rules-live.py --password ***` | 真写一次 → 用同一份 params/body 跑 `run_verify` → 判定 verified；末尾还会**反向自检**（故意传错值，必须判 failed） |

为什么两层都要：静态测试在 `rbac_roles.update_repos` 上全绿，但规则把 `data` 当成对象列表，
而接口实际返回 `{"data": {"repo_ids": [283]}}` —— 静态测试看不出这种错，真打一次接口立刻红。

覆盖口径用 `python tools/gen_verify_all.py --check` 查，当前 **144 个写操作 = 126 条规则 + 18 条不可验证，未覆盖 0**（2026-12-04 重抽）。
