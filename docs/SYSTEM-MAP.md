# 系统地图（自动生成）

> 由 `deploy/scripts/gen-system-map.py` 从**运行时**生成：gin 路由 + RBAC 权限表 + 前端源码。
> 不要手改这个文件；改了代码就重跑脚本。`--check` 模式会在 CI 里比对 diff。

- 生成时间：2026-12-16 20:40
- 后端路由：**177** 条（ZebraCICD）
- 权限点：**317** 个（RBAC functions）
- 组件：**79** 个（RBAC components，源码登记 89 个）
- 菜单：**61** 个（RBAC menus）
- 前端路由：**69** 条（routes.tsx）

## 1. 菜单树

| 菜单 | 路径 | 父级 |
|---|---|---|
| 权限管理 | `-` | - |
| 总览 | `-` | - |
| 告警处置 | `/alerting` | - |
| 智能运维 | `/agent` | - |
| 知识库 | `/knowledge` | - |
| 发布中心 | `/publish` | - |
| 基础设施 | `/infra` | - |
| 平台管理 | `/platform` | - |
| 首页 | `/home` | 总览 |
| 收藏夹 | `/favorites` | 总览 |
| 用户管理 | `/org/users` | 组织管理 |
| 部门管理 | `/org/dept` | 组织管理 |
| 职务管理 | `/org/positions` | 组织管理 |
| 岗位管理 | `/org/job` | 组织管理 |
| 事件中心 | `/agent/console` | 智能运维 |
| 审批中心 | `/agent/approvals` | 智能运维 |
| 系统架构 | `/agent/topology` | 智能运维 |
| 能力管理 | `/agent/capabilities` | 智能运维 |
| 模型配置 | `/agent/models` | 智能运维 |
| 记忆管理 | `/agent/memory` | 智能运维 |
| MCP 服务器 | `/agent/mcp` | 智能运维 |
| 角色授权 | `/permission/author` | 菜单权限 |
| 角色管理 | `/permission/roles` | 菜单权限 |
| 功能管理 | `/permission/functions` | 菜单权限 |
| 菜单管理 | `/permission/menus` | 菜单权限 |
| 分组管理 | `/permission/groups` | 菜单权限 |
| 组件管理 | `/permission/component` | 菜单权限 |
| 发布任务 | `/publish/tasks` | 发布中心 |
| 项目管理 | `/publish/projects` | 发布中心 |
| 环境配置 | `/publish/config/env` | 发布中心 |
| 发布模板 | `/publish/templates` | 发布中心 |
| 项目列表 | `/publish/repos` | 项目管理 |
| 应用管理 | `/publish/applications` | 项目管理 |
| 构建模板 | `/publish/templates/build` | 发布模板 |
| 部署模板 | `/publish/templates/deployment` | 发布模板 |
| 构建参数 | `/publish/templates/params/build` | 发布模板 |
| 部署参数 | `/publish/templates/params/deployment` | 发布模板 |
| 容器集群 | `/infra/k8s` | 基础设施 |
| 主机管理 | `/infra/linux` | 基础设施 |
| 代码仓库 | `/infra/git` | 基础设施 |
| 镜像仓库 | `/infra/registry` | 基础设施 |
| 云厂商 | `/infra/vendor` | 基础设施 |
| 语言环境 | `/infra/language` | 基础设施 |
| 操作审计 | `/infra/audit` | 基础设施 |
| 路由管理 | `/gateway/routes` | 网关配置 |
| 白名单 | `/gateway/whitelist` | 网关配置 |
| 知识检索 | `/knowledge/search` | 知识库 |
| 文档管理 | `/knowledge/documents` | 知识库 |
| 集合管理 | `/knowledge/collections` | 知识库 |
| 请求日志 | `/governance/logs` | 平台治理 |
| 审计回放 | `/governance/audit-replay` | 平台治理 |
| 平台设置 | `/settings` | 平台治理 |
| 组织管理 | `/org` | 平台管理 |
| 菜单权限 | `/permission` | 平台管理 |
| 网关配置 | `/gateway` | 平台管理 |
| 平台治理 | `/governance` | 平台管理 |
| 告警中心 | `/alerts` | 告警处置 |
| 处置预案 | `/playbooks` | 告警处置 |
| 任务调度 | `/jobs` | 告警处置 |
| 接入映射 | `/mappings` | 告警处置 |
| 通知路由 | `/notification` | 告警处置 |

## 2. 接口清单（按分组）

| 分组 | 方法 | URI | 权限点 |
|---|---|---|---|
| 发布中心 | GET | `/cicd/api/application/template` | ✅ |
| 发布中心 | POST | `/cicd/api/application/template` | ✅ |
| 发布中心 | GET | `/cicd/api/application/template/environment` | ✅ |
| 发布中心 | GET | `/cicd/api/application/template/{id}` | ✅ |
| 发布中心 | PUT | `/cicd/api/application/template/{id}` | ✅ |
| 发布中心 | DELETE | `/cicd/api/application/template/{id}` | ✅ |
| 发布中心 | POST | `/cicd/api/application/template/{id}/copy` | ✅ |
| 发布中心 | GET | `/cicd/api/application/template/{id}/history` | ✅ |
| 发布中心 | GET | `/cicd/api/applications` | ✅ |
| 发布中心 | POST | `/cicd/api/applications` | ✅ |
| 发布中心 | GET | `/cicd/api/applications/{id}` | ✅ |
| 发布中心 | PUT | `/cicd/api/applications/{id}` | ✅ |
| 发布中心 | DELETE | `/cicd/api/applications/{id}` | ✅ |
| 发布中心 | GET | `/cicd/api/deploys` | ✅ |
| 发布中心 | POST | `/cicd/api/deploys` | ✅ |
| 发布中心 | POST | `/cicd/api/deploys/batch` | ✅ |
| 发布中心 | GET | `/cicd/api/deploys/batch/{batchID}` | ✅ |
| 发布中心 | POST | `/cicd/api/deploys/batch/{batchID}/cancel` | ✅ |
| 发布中心 | POST | `/cicd/api/deploys/batch/{batchID}/reorder` | ✅ |
| 发布中心 | POST | `/cicd/api/deploys/batch/{batchID}/retry` | ✅ |
| 发布中心 | GET | `/cicd/api/deploys/git-refs` | ✅ |
| 发布中心 | GET | `/cicd/api/deploys/preflight` | ✅ |
| 发布中心 | POST | `/cicd/api/deploys/preview` | ✅ |
| 发布中心 | GET | `/cicd/api/deploys/{id}` | ✅ |
| 发布中心 | GET | `/cicd/api/deploys/{id}/approval` | ❌ |
| 发布中心 | POST | `/cicd/api/deploys/{id}/approve` | ❌ |
| 发布中心 | POST | `/cicd/api/deploys/{id}/cancel` | ✅ |
| 发布中心 | GET | `/cicd/api/deploys/{id}/diff` | ❌ |
| 发布中心 | GET | `/cicd/api/deploys/{id}/events` | ✅ |
| 发布中心 | GET | `/cicd/api/deploys/{id}/logs` | ✅ |
| 发布中心 | GET | `/cicd/api/deploys/{id}/previous-success` | ✅ |
| 发布中心 | POST | `/cicd/api/deploys/{id}/redeploy` | ✅ |
| 发布中心 | POST | `/cicd/api/deploys/{id}/reject` | ❌ |
| 发布中心 | POST | `/cicd/api/deploys/{id}/rollback` | ✅ |
| 发布中心 | GET | `/cicd/api/deploys/{id}/versions` | ✅ |
| 发布中心 | GET | `/cicd/api/repos` | ✅ |
| 发布中心 | POST | `/cicd/api/repos` | ✅ |
| 发布中心 | GET | `/cicd/api/repos/departments` | ✅ |
| 发布中心 | GET | `/cicd/api/repos/gitlab-url/{repoID}` | ✅ |
| 发布中心 | GET | `/cicd/api/repos/{id}` | ✅ |
| 发布中心 | PUT | `/cicd/api/repos/{id}` | ✅ |
| 发布中心 | DELETE | `/cicd/api/repos/{id}` | ✅ |
| 发布中心 | GET | `/cicd/api/repos/{id}/detail` | ✅ |
| 发布中心 | GET | `/cicd/api/repos/{id}/templates` | ✅ |
| 发布中心 | GET | `/cicd/api/templates/build` | ✅ |
| 发布中心 | POST | `/cicd/api/templates/build` | ✅ |
| 发布中心 | GET | `/cicd/api/templates/build/{id}` | ✅ |
| 发布中心 | PUT | `/cicd/api/templates/build/{id}` | ✅ |
| 发布中心 | DELETE | `/cicd/api/templates/build/{id}` | ✅ |
| 发布中心 | GET | `/cicd/api/templates/build/{id}/history` | ✅ |
| 发布中心 | POST | `/cicd/api/templates/build/{id}/repos/{repoId}` | ✅ |
| 发布中心 | DELETE | `/cicd/api/templates/build/{id}/repos/{repoId}` | ✅ |
| 发布中心 | GET | `/cicd/api/templates/deployment` | ✅ |
| 发布中心 | POST | `/cicd/api/templates/deployment` | ✅ |
| 发布中心 | GET | `/cicd/api/templates/deployment/{id}` | ✅ |
| 发布中心 | PUT | `/cicd/api/templates/deployment/{id}` | ✅ |
| 发布中心 | DELETE | `/cicd/api/templates/deployment/{id}` | ✅ |
| 发布中心 | GET | `/cicd/api/templates/deployment/{id}/history` | ✅ |
| 发布中心 | GET | `/cicd/api/templates/deployment/{id}/repos` | ✅ |
| 发布中心 | POST | `/cicd/api/templates/deployment/{id}/repos/{repoId}` | ✅ |
| 发布中心 | DELETE | `/cicd/api/templates/deployment/{id}/repos/{repoId}` | ✅ |
| 基础设施 | GET | `/cicd/api/approvals` | ❌ |
| 基础设施 | GET | `/cicd/api/audit-logs` | ✅ |
| 基础设施 | GET | `/cicd/api/audit-logs/actions` | ✅ |
| 基础设施 | GET | `/cicd/api/authz/capabilities` | ✅ |
| 基础设施 | GET | `/cicd/api/deploy-operations` | ❌ |
| 基础设施 | GET | `/cicd/api/deploy-operations/batch/{batch_id}` | ❌ |
| 基础设施 | GET | `/cicd/api/deploy-operations/task/{task_id}` | ❌ |
| 基础设施 | GET | `/cicd/api/environments` | ✅ |
| 基础设施 | POST | `/cicd/api/environments` | ✅ |
| 基础设施 | GET | `/cicd/api/environments/{id}` | ✅ |
| 基础设施 | PUT | `/cicd/api/environments/{id}` | ✅ |
| 基础设施 | DELETE | `/cicd/api/environments/{id}` | ✅ |
| 基础设施 | GET | `/cicd/api/git-servers` | ✅ |
| 基础设施 | POST | `/cicd/api/git-servers` | ✅ |
| 基础设施 | POST | `/cicd/api/git-servers/test` | ✅ |
| 基础设施 | PUT | `/cicd/api/git-servers/{id}` | ✅ |
| 基础设施 | DELETE | `/cicd/api/git-servers/{id}` | ✅ |
| 基础设施 | POST | `/cicd/api/git-servers/{id}/import-repos` | ✅ |
| 基础设施 | GET | `/cicd/api/git-servers/{id}/project` | ✅ |
| 基础设施 | GET | `/cicd/api/git-servers/{id}/projects` | ✅ |
| 基础设施 | GET | `/cicd/api/git-servers/{id}/refs` | ✅ |
| 基础设施 | POST | `/cicd/api/git-servers/{id}/sync-repos` | ✅ |
| 基础设施 | POST | `/cicd/api/git-servers/{id}/test` | ✅ |
| 基础设施 | GET | `/cicd/api/image-registries` | ✅ |
| 基础设施 | POST | `/cicd/api/image-registries` | ✅ |
| 基础设施 | GET | `/cicd/api/image-registries/{id}` | ✅ |
| 基础设施 | PUT | `/cicd/api/image-registries/{id}` | ✅ |
| 基础设施 | DELETE | `/cicd/api/image-registries/{id}` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters` | ✅ |
| 基础设施 | POST | `/cicd/api/k8s/clusters` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/health` | ✅ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/parse-kubeconfig` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}` | ✅ |
| 基础设施 | PUT | `/cicd/api/k8s/clusters/{id}` | ✅ |
| 基础设施 | DELETE | `/cicd/api/k8s/clusters/{id}` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/configmaps` | ✅ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/{id}/configmaps/versions/{vid}/restore` | ❌ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/configmaps/{name}` | ✅ |
| 基础设施 | PUT | `/cicd/api/k8s/clusters/{id}/configmaps/{name}` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/configmaps/{name}/versions` | ❌ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/{id}/connect` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/cronjobs` | ✅ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/{id}/cronjobs/{name}/suspend` | ❌ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/{id}/cronjobs/{name}/trigger` | ❌ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/deployments/{name}` | ✅ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/{id}/deployments/{name}/restart` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/diagnose-context` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/events` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/hpas` | ✅ |
| 基础设施 | PUT | `/cicd/api/k8s/clusters/{id}/hpas/{name}` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/jobs` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/jobs/{job}/logs` | ❌ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/namespaces` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/nodes` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/overview` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/pods` | ✅ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/{id}/pods/batch-delete` | ❌ |
| 基础设施 | DELETE | `/cicd/api/k8s/clusters/{id}/pods/{namespace}/{name}` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/pods/{pod}/download` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/pods/{pod}/events` | ✅ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/{id}/pods/{pod}/exec` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/pods/{pod}/logs` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/pods/{pod}/terminal` | ✅ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/{id}/pods/{pod}/upload` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/pvcs` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/secrets` | ✅ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/{id}/secrets/versions/{vid}/restore` | ❌ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/secrets/{name}` | ✅ |
| 基础设施 | PUT | `/cicd/api/k8s/clusters/{id}/secrets/{name}` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/secrets/{name}/versions` | ❌ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/workloads` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/workloads/{kind}/{name}/pods` | ✅ |
| 基础设施 | GET | `/cicd/api/k8s/clusters/{id}/workloads/{kind}/{name}/resources` | ✅ |
| 基础设施 | PUT | `/cicd/api/k8s/clusters/{id}/workloads/{kind}/{name}/resources` | ✅ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/{id}/workloads/{kind}/{name}/restart` | ✅ |
| 基础设施 | POST | `/cicd/api/k8s/clusters/{id}/workloads/{kind}/{name}/scale` | ✅ |
| 基础设施 | GET | `/cicd/api/languages` | ✅ |
| 基础设施 | POST | `/cicd/api/languages` | ✅ |
| 基础设施 | GET | `/cicd/api/languages/{id}` | ✅ |
| 基础设施 | PUT | `/cicd/api/languages/{id}` | ✅ |
| 基础设施 | DELETE | `/cicd/api/languages/{id}` | ✅ |
| 基础设施 | GET | `/cicd/api/linux-machines` | ✅ |
| 基础设施 | POST | `/cicd/api/linux-machines` | ✅ |
| 基础设施 | POST | `/cicd/api/linux-machines/batch-command` | ✅ |
| 基础设施 | GET | `/cicd/api/linux-machines/{id}` | ✅ |
| 基础设施 | PUT | `/cicd/api/linux-machines/{id}` | ✅ |
| 基础设施 | DELETE | `/cicd/api/linux-machines/{id}` | ✅ |
| 基础设施 | POST | `/cicd/api/linux-machines/{id}/connect` | ✅ |
| 基础设施 | GET | `/cicd/api/linux-machines/{id}/containers` | ✅ |
| 基础设施 | GET | `/cicd/api/linux-machines/{id}/containers/{cid}/logs` | ✅ |
| 基础设施 | GET | `/cicd/api/linux-machines/{id}/containers/{cid}/terminal` | ✅ |
| 基础设施 | POST | `/cicd/api/linux-machines/{id}/containers/{cid}/{action}` | ✅ |
| 基础设施 | GET | `/cicd/api/linux-machines/{id}/download` | ✅ |
| 基础设施 | GET | `/cicd/api/linux-machines/{id}/metrics` | ✅ |
| 基础设施 | GET | `/cicd/api/linux-machines/{id}/terminal` | ✅ |
| 基础设施 | POST | `/cicd/api/linux-machines/{id}/upload` | ✅ |
| 基础设施 | GET | `/cicd/api/meta/routes` | ✅ |
| 基础设施 | POST | `/cicd/api/notify/test` | ❌ |
| 基础设施 | GET | `/cicd/api/param-templates` | ✅ |
| 基础设施 | POST | `/cicd/api/param-templates` | ✅ |
| 基础设施 | GET | `/cicd/api/param-templates/{id}` | ✅ |
| 基础设施 | PUT | `/cicd/api/param-templates/{id}` | ✅ |
| 基础设施 | DELETE | `/cicd/api/param-templates/{id}` | ✅ |
| 基础设施 | GET | `/cicd/api/param-templates/{id}/history` | ❌ |
| 基础设施 | POST | `/cicd/api/param-templates/{id}/history/{historyId}/restore` | ❌ |
| 基础设施 | GET | `/cicd/api/servers/{id}/containers/{containerID}/attach` | ✅ |
| 基础设施 | POST | `/cicd/api/servers/{id}/containers/{containerID}/exec` | ✅ |
| 基础设施 | GET | `/cicd/api/stats/deploys` | ✅ |
| 基础设施 | GET | `/cicd/api/stats/deploys/by-operator` | ✅ |
| 基础设施 | GET | `/cicd/api/vendors` | ✅ |
| 基础设施 | POST | `/cicd/api/vendors` | ✅ |
| 基础设施 | GET | `/cicd/api/vendors/{id}` | ✅ |
| 基础设施 | PUT | `/cicd/api/vendors/{id}` | ✅ |
| 基础设施 | DELETE | `/cicd/api/vendors/{id}` | ✅ |
| 基础设施 | GET | `/favicon.ico` | ✅ |
| 基础设施 | GET | `/metrics` | ❌ |

## 3. 组件清单

| 分组 | 组件 | 说明 | 代码引用 |
|---|---|---|---|
| - | `infra_k8s_event_view` | 集群-查看集群事件 | ✅ |
| - | `infra_k8s_node_view` | 集群-查看节点 | ✅ |
| - | `infra_k8s_pod_diagnose` | 集群-小马诊断 | ✅ |
| - | `infra_k8s_pod_events` | 集群-查看 Pod 事件 | ✅ |
| - | `infra_k8s_pod_logs` | 集群-查看 Pod 日志 | ✅ |
| - | `infra_k8s_pod_terminal` | 集群-进入 Pod 终端 | ✅ |
| - | `infra_k8s_workload_restart` | 集群-重启工作负载 | ✅ |
| - | `infra_k8s_workload_view` | 集群-查看工作负载 | ✅ |
| - | `knowledge_collection_create` | 知识库-新建集合 | ✅ |
| - | `knowledge_collection_delete` | 知识库-删除集合 | ✅ |
| - | `knowledge_collection_update` | 知识库-编辑集合 | ✅ |
| - | `knowledge_doc_create` | 知识库-新建文档 | ✅ |
| - | `knowledge_doc_delete` | 知识库-删除文档 | ✅ |
| - | `knowledge_doc_publish` | 知识库-发布/归档文档 | ✅ |
| - | `knowledge_doc_update` | 知识库-编辑文档 | ✅ |
| 发布管理 | `publish_app_add` | 发布-新增应用 | ✅ |
| 发布管理 | `publish_app_delete` | 发布-删除应用 | ✅ |
| 发布管理 | `publish_app_edit` | 发布-编辑应用 | ✅ |
| 发布管理 | `publish_app_sync` | 发布-同步应用 | ✅ |
| 基础设施 | `infra_git_add` | 基础设施-新增代码仓库 | ✅ |
| 基础设施 | `infra_git_delete` | 基础设施-删除代码仓库 | ✅ |
| 基础设施 | `infra_git_edit` | 基础设施-编辑代码仓库 | ✅ |
| 基础设施 | `infra_git_sync` | 基础设施-同步代码仓库 | ✅ |
| 基础设施 | `infra_git_test` | 基础设施-测试代码仓库连接 | ✅ |
| 基础设施 | `infra_k8s_add` | 基础设施-新增集群 | ✅ |
| 基础设施 | `infra_k8s_delete` | 基础设施-删除集群 | ✅ |
| 基础设施 | `infra_k8s_edit` | 基础设施-编辑集群 | ✅ |
| 基础设施 | `infra_k8s_test` | 基础设施-测试集群连接 | ✅ |
| 基础设施 | `infra_language_add` | 基础设施-新增开发语言 | ✅ |
| 基础设施 | `infra_language_delete` | 基础设施-删除开发语言 | ✅ |
| 基础设施 | `infra_language_edit` | 基础设施-编辑开发语言 | ✅ |
| 基础设施 | `infra_linux_add` | 基础设施-新增节点 | ✅ |
| 基础设施 | `infra_linux_batch` | 基础设施-批量执行命令 | ✅ |
| 基础设施 | `infra_linux_delete` | 基础设施-删除节点 | ✅ |
| 基础设施 | `infra_linux_edit` | 基础设施-编辑节点 | ✅ |
| 基础设施 | `infra_linux_metrics` | 基础设施-查看主机指标 | ✅ |
| 基础设施 | `infra_linux_test` | 基础设施-测试节点连接 | ✅ |
| 基础设施 | `infra_registry_add` | 基础设施-新增镜像仓库 | ✅ |
| 基础设施 | `infra_registry_delete` | 基础设施-删除镜像仓库 | ✅ |
| 基础设施 | `infra_registry_edit` | 基础设施-编辑镜像仓库 | ✅ |
| 基础设施 | `infra_vendor_add` | 基础设施-新增云服务商 | ✅ |
| 基础设施 | `infra_vendor_delete` | 基础设施-删除云服务商 | ✅ |
| 基础设施 | `infra_vendor_edit` | 基础设施-编辑云服务商 | ✅ |
| 权限管理 | `permission_component_add` | 权限-新增组件 | ✅ |
| 权限管理 | `permission_component_delete` | 权限-删除组件 | ✅ |
| 权限管理 | `permission_component_edit` | 权限-编辑组件 | ✅ |
| 权限管理 | `permission_component_sync` | 权限-同步组件 | ✅ |
| 权限管理 | `permission_function_add` | 权限-新增功能 | ✅ |
| 权限管理 | `permission_function_delete` | 权限-删除功能 | ✅ |
| 权限管理 | `permission_function_edit` | 权限-编辑功能 | ✅ |
| 权限管理 | `permission_function_sync` | 权限-同步功能 | ✅ |
| 权限管理 | `permission_group_add` | 权限-新增分组 | ✅ |
| 权限管理 | `permission_group_delete` | 权限-删除分组 | ✅ |
| 权限管理 | `permission_group_edit` | 权限-编辑分组 | ✅ |
| 权限管理 | `permission_menu_add` | 权限-新增菜单 | ✅ |
| 权限管理 | `permission_menu_delete` | 权限-删除菜单 | ✅ |
| 权限管理 | `permission_menu_edit` | 权限-编辑菜单 | ✅ |
| 权限管理 | `permission_menu_sync` | 权限-同步菜单 | ✅ |
| 权限管理 | `permission_role_add` | 权限-新增角色 | ✅ |
| 权限管理 | `permission_role_delete` | 权限-删除角色 | ✅ |
| 权限管理 | `permission_role_edit` | 权限-编辑角色 | ✅ |
| 组织管理 | `org_dept_add` | 组织-新增部门 | ✅ |
| 组织管理 | `org_dept_delete` | 组织-删除部门 | ✅ |
| 组织管理 | `org_dept_edit` | 组织-编辑部门 | ✅ |
| 组织管理 | `org_job_add` | 组织-新增岗位 | ✅ |
| 组织管理 | `org_job_delete` | 组织-删除岗位 | ✅ |
| 组织管理 | `org_job_edit` | 组织-编辑岗位 | ✅ |
| 组织管理 | `org_position_add` | 组织-新增职位 | ✅ |
| 组织管理 | `org_position_delete` | 组织-删除职位 | ✅ |
| 组织管理 | `org_position_edit` | 组织-编辑职位 | ✅ |
| 组织管理 | `org_user_add` | 组织-新增用户 | ✅ |
| 组织管理 | `org_user_delete` | 组织-删除用户 | ✅ |
| 组织管理 | `org_user_edit` | 组织-编辑用户 | ✅ |
| 网关管理 | `gateway_route_add` | 网关-新增路由 | ✅ |
| 网关管理 | `gateway_route_delete` | 网关-删除路由 | ✅ |
| 网关管理 | `gateway_route_edit` | 网关-编辑路由 | ✅ |
| 网关管理 | `gateway_route_reload` | 网关-重载路由 | ✅ |
| 网关管理 | `gateway_whitelist_add` | 网关-新增白名单 | ✅ |
| 网关管理 | `gateway_whitelist_delete` | 网关-删除白名单 | ✅ |

## 4. 覆盖缺口

- **20 条路由没有对应权限点**（普通用户访问会被拒）：
  - `GET /cicd/api/k8s/clusters/{id}/configmaps/{name}/versions`
  - `GET /cicd/api/k8s/clusters/{id}/secrets/{name}/versions`
  - `GET /cicd/api/k8s/clusters/{id}/jobs/{job}/logs`
  - `GET /cicd/api/deploys/{id}/diff`
  - `GET /cicd/api/deploys/{id}/approval`
  - `GET /cicd/api/deploy-operations`
  - `GET /cicd/api/deploy-operations/task/{task_id}`
  - `GET /cicd/api/deploy-operations/batch/{batch_id}`
  - `GET /cicd/api/approvals`
  - `GET /cicd/api/param-templates/{id}/history`
  - `GET /metrics`
  - `POST /cicd/api/k8s/clusters/{id}/cronjobs/{name}/suspend`
  - `POST /cicd/api/k8s/clusters/{id}/cronjobs/{name}/trigger`
  - `POST /cicd/api/k8s/clusters/{id}/configmaps/versions/{vid}/restore`
  - `POST /cicd/api/k8s/clusters/{id}/pods/batch-delete`
  - `POST /cicd/api/k8s/clusters/{id}/secrets/versions/{vid}/restore`
  - `POST /cicd/api/deploys/{id}/reject`
  - `POST /cicd/api/deploys/{id}/approve`
  - `POST /cicd/api/param-templates/{id}/history/{historyId}/restore`
  - `POST /cicd/api/notify/test`
- **5 个菜单没有前端路由**（点了会 404）：
  - `/org`
  - `/permission`
  - `/gateway`
  - `/publish/templates/params/build`
  - `/publish/templates/params/deployment`
- **7 条前端路由没有菜单入口**（只能靠 URL 直达）：
  - `/publish/projects/:id`
  - `/publish/project`
  - `/publish/templates/params/:kind`
  - `/infra/logs`
  - `/governance/settings`
  - `/infra/k8s/:id`
  - `/infra/linux/:id`

