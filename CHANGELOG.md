# Changelog

本仓库的所有重要变更记录于此。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本遵循[语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Fixed
- 契约快照补齐 12 条漏登记接口（favorites / approvals / notify），257 → **287 路由**
- 工具目录重生成：**46 工具 / 270 动作**（126 read / 107 write / 37 destructive），
  写操作 **144**（126 条验证规则 + 18 条明确不可验证，未覆盖 0）
- `gen_catalog.py` 把 `/__internal` 排除出工具面——网关内部运维口不该给模型调用
- `gen_verify_all.py` 不再产出 `then.action` 为空的假覆盖规则，改为「明确不可验证」
- `verify_rules.yaml` 8 处 then 动作跟随 id 改名（`get_by_task` → `get_one_2`、`get_by_batch` → `get_one`）
- `descriptions.zh.yaml` 修一处非法多行 YAML（`rbac_roles`，ScannerError 导致工具同步直接崩）

## [1.0.0] - 2026-11-30

### Added
- 首个开源版本：AI 层：MCP 工具面 + 控制面 + 小马助手
- 43 工具 / 237 动作的 MCP 工具面（read/write/destructive 分级，写操作审批+验证+回滚）
- 控制面 API：事件状态机、审批、审计、平台设置
- 小马助手（SSE 对话，工具调用，写操作确认卡）
- 知识库 RAG 工具与技能/记忆管理

> 1.0.0 之前的历史变更见 git 提交记录与 tags。
