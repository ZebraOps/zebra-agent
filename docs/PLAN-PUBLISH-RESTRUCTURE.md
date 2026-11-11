# 发布系统改造方案：项目 → 应用 → 环境，模板占位符化

> 状态：**方案（未实施）**　日期：2026-11-11　范围：ZebraCICD + ZebraAdmin 发布中心
> 依据：本机库 `zebra_cicd` 真实数据 + 现有代码位置，不写"理论上"。

---

## 1. 现状（真实数据与代码位置）

### 1.1 菜单（现在）

```
发布中心
├─ 构建任务        /publish/tasks
├─ 项目管理        ← 分组节点，无独立页面（点它跳到项目列表）
│  ├─ 项目列表      /publish/repos      ← 其实是「代码仓库列表」
│  └─ 应用管理      /publish/applications
├─ 模板配置        ← 分组节点
│  ├─ 构建模板      /publish/templates/build
│  └─ 部署模板      /publish/templates/deployment
└─ 环境配置        /publish/config/env
```

问题：**"项目"和"仓库"混为一谈**。菜单写「项目管理」，点进去是仓库列表；应用挂在仓库上（`applications.repo_id`），
没有"项目"这一层实体，所以应用无法表达"属于哪个项目"。

### 1.2 数据（本机实际）

| 表 | 行数 | 说明 |
|---|---|---|
| `repos` | 9 | 待办服务、演示应用、ZebraAdmin/CICD/RBAC/Gateway/RAG、ZebraAgent、zoovatar |
| `applications` | 2 | 待办服务(repo 1)、演示应用(repo 2) |
| `environments` | 3 | 开发环境(2)、预发环境(3)、生产环境(4) |
| `build_templates` | 1 | zebra-demo-build（dockerfile + Jenkinsfile） |
| `deployment_templates` | 2 | |
| `application_deployments` | 2 | 演示应用 × 开发/预发 |
| `repo_templates` | 1 | 只有 repo 2 绑了构建模板 |
| `repo_deployment_templates` | 1 | 只有 repo 2 绑了部署模板 |

`repos.repo_build_path` **9 条全空**——构建路径目前没有地方表达，只能默认仓库根目录。

### 1.3 模板现状（问题核心）

渲染函数 `internal/service/deployService.go:719 renderTemplate()` 只支持 **4 个占位符**：

| 占位符 | 来源 | 备注 |
|---|---|---|
| `{{PROJECT_NAME}}` | `repo.EName` | 名字叫项目，实际取的是仓库 |
| `{{NAMESPACE}}` | task | |
| `{{IMAGE_TAG}}` | task | |
| `{{ENV_NAME}}` | **`env-<id>`** | **不是环境名**，是拼出来的 `env-2` |

而现有部署模板里，本该参数化的东西是**硬编码**的：

```yaml
image: "172.19.0.1:5000/zebraops/todo-service:{{IMAGE_TAG}}"   # registry + harbor 项目 + 镜像名 全写死
containerPort: 8000                                            # 端口写死
replicas: 1                                                    # 副本写死
```

构建模板同样硬编码（Jenkinsfile 里）：

```groovy
branches: [[name: params.TARGET_BRANCH]]
sh "curl -fsS http://172.19.0.1:5000/v2/zebraops/todo-service/tags/list | ..."   # 仓库地址写死
```

**结论：现在这套模板只服务得了"演示应用"这一个仓库。** 换任何一个仓库都得新建一套模板，模板数量会随仓库数线性膨胀——
这就是你说的"公用变量拆成占位符"要解决的问题。

### 1.4 部署模板缺的东西

现有两个模板，都是"只有一个 Deployment"的量级：

| 模板 | 长度 | Service | 探针 | resources | HPA |
|---|---|---|---|---|---|
| id=1 `todo-service-deploy`（演示应用在用） | 526 B | ✗ | ✗ | ✗ | ✗ |
| id=3 `multi-kind-e2e`（E2E 测试遗留） | 1845 B | ✓ | ✗ | ✗ | ✗ |

也就是说：**应用页面里配的健康检查、资源、HPA，在当前模板下压根到不了集群**。
（`zebra-demo` 现在能跑，是因为它手工带了一部分，不是模板给的。`id=3` 是测试遗留物，方案落地时一并清理。）

---

## 2. 把需求拆成 5 件事

| # | 你的原话 | 落地含义 |
|---|---|---|
| 1 | 移除项目管理只保留项目管理，应用应该转移到项目管理下面 | 菜单去掉"项目列表"这一层；**项目**成为一级实体，应用挂在项目下 |
| 2 | 应用是基于项目创建的 | 数据模型：项目 1—N 应用；应用不能脱离项目存在 |
| 3 | 应用又分环境 | 应用 × 环境 = 一套部署配置（已有 `application_deployments`，保留并按新层级挂） |
| 4 | 构建/部署模板把公用变量拆成占位符，增加构建参数、部署参数模板 | 占位符引擎 + **参数模板**（可复用的键值集合） |
| 5 | 部署模板基础应包含服务、HPA、健康检查、requests/limits 等通用指标 | 出一套标准骨架模板，占位符驱动 |

---

## 3. 目标信息架构

### 3.1 菜单（改造后）

```
发布中心
├─ 构建任务          /publish/tasks
├─ 项目管理          /publish/projects          ← 一级页面：项目列表（不再是分组节点）
│  └─ 项目详情        /publish/projects/:id      ← Tab：概览 / 应用 / 环境 / 模板绑定
│     └─ 应用详情      /publish/projects/:id/apps/:appId  ← Tab：概览 / 环境配置 / 发布记录
├─ 模板配置
│  ├─ 构建模板        /publish/templates/build
│  ├─ 部署模板        /publish/templates/deployment
│  ├─ 构建参数        /publish/templates/params/build      ← 新增
│  └─ 部署参数        /publish/templates/params/deployment ← 新增
└─ 环境配置          /publish/config/env
```

变化点：
- 删掉「项目列表」独立菜单（内容并入 `项目管理`）
- 「项目管理」从分组节点变成真页面
- 应用不再有独立的顶级菜单（从项目详情里进），但保留直达路由 `/publish/projects/:id/apps/:appId`
- 模板配置下多两个「参数」子项

### 3.2 下钻路径（三级）

```
项目（1 个代码仓库为主，可扩展多仓库）
 └─ 应用（一个可部署的服务，如 todo-service）
     └─ 环境（开发 / 预发 / 生产）→ 部署配置（集群、命名空间、模板、参数覆盖）
```

创建流程固定为：**先建项目（绑仓库）→ 项目下建应用（填 Harbor 项目 / 镜像名 / 健康检查）→ 应用下配环境（选集群、命名空间、模板、参数）**。
不能像现在这样"先建应用再随手挂个仓库"。

---

## 4. 数据模型改造

### 4.1 新增 `projects`

把现有 `repos` 的语义拆成"项目"和"代码仓库"两层。P0 阶段**一个项目一个仓库**，字段直接复用，避免大搬迁：

```sql
CREATE TABLE projects (
  id BIGSERIAL PRIMARY KEY,
  name        VARCHAR(255) NOT NULL,          -- 中文名（原 repos.c_name）
  code        VARCHAR(255) NOT NULL UNIQUE,   -- 英文标识（原 repos.e_name），用于 {{PROJECT_CODE}}
  description TEXT,
  language    VARCHAR(100),                   -- python / go / typescript
  build_path  VARCHAR(255),                   -- 构建上下文目录（原 repos.repo_build_path，现在全空）
  platform    VARCHAR(100) DEFAULT 'k8s',
  git_server_id BIGINT,
  repo_url    TEXT,
  repo_ssh_url TEXT,
  owner       VARCHAR(100),
  department  VARCHAR(100),
  enabled     BOOLEAN DEFAULT TRUE,
  created_at  TIMESTAMPTZ, updated_at TIMESTAMPTZ
);
```

### 4.2 `applications` 改挂项目

```sql
ALTER TABLE applications ADD COLUMN project_id BIGINT REFERENCES projects(id);
-- 迁移：project_id = 原 repo_id（现有 2 个应用 1:1 对应得上）
-- 过渡期保留 repo_id 只读，P2 删除
```

新增字段（现在缺，模板要用）：

```sql
ALTER TABLE applications
  ADD COLUMN service_port     INT,                -- 容器端口（现在写死在模板里）
  ADD COLUMN health_check_path VARCHAR(255) DEFAULT '/health',
  ADD COLUMN health_check_type VARCHAR(20) DEFAULT 'http';
```

### 4.3 新增参数模板两张表（或一张 + type 区分）

```sql
CREATE TABLE param_templates (
  id BIGSERIAL PRIMARY KEY,
  name        VARCHAR(255) NOT NULL,
  kind        VARCHAR(20) NOT NULL,      -- build | deployment
  description TEXT,
  items       JSONB NOT NULL,            -- [{key,label,type,default,required,enum,desc}]
  created_at TIMESTAMPTZ, updated_at TIMESTAMPTZ
);
```

`items` 示例（部署参数模板「标准资源档」）：

```json
[
  {"key":"REPLICAS",      "type":"number","default":2,  "desc":"副本数"},
  {"key":"CPU_REQUEST",   "type":"string","default":"200m"},
  {"key":"CPU_LIMIT",     "type":"string","default":"1000m"},
  {"key":"MEM_REQUEST",   "type":"string","default":"256Mi"},
  {"key":"MEM_LIMIT",     "type":"string","default":"512Mi"},
  {"key":"HPA_MIN",       "type":"number","default":2},
  {"key":"HPA_MAX",       "type":"number","default":6},
  {"key":"HPA_CPU_TARGET","type":"number","default":70}
]
```

### 4.4 绑定关系

```sql
ALTER TABLE applications
  ADD COLUMN build_param_template_id      BIGINT REFERENCES param_templates(id),
  ADD COLUMN deployment_param_template_id BIGINT REFERENCES param_templates(id);
```

按「就近覆盖」四级绑定：

| 层级 | 存哪 | 用途 |
|---|---|---|
| 项目 | `projects.*_param_template_id` | 同项目下所有应用默认用哪套参数 |
| 应用 | `applications.*_param_template_id` | 应用的通用档位（覆盖项目） |
| 应用 × 环境 | `application_deployments.params_override` (JSONB) | 生产改副本数、提资源，只覆盖要动的键 |

---

## 5. 模板体系

### 5.1 占位符规范

- 语法：`{{KEY}}`，大写字母+下划线，**不再允许中文和空格**
- 渲染时机：**建任务时**（不是部署时），渲染结果落进 `deploy_tasks.rendered_manifest` 供排查
- 未解析的占位符：**直接阻断**，报"模板占位符 {{X}} 没有值"
  （现在是静默留在 YAML 里，apply 到集群才炸，错误信息看不懂）

### 5.2 内置占位符（运行时注入，不可覆盖）

| 占位符 | 值来源 |
|---|---|
| `{{PROJECT_CODE}}` / `{{PROJECT_NAME}}` | 项目 code / name |
| `{{APP_CODE}}` / `{{APP_NAME}}` | 应用 e_name / c_name |
| `{{ENV_CODE}}` / `{{ENV_NAME}}` | 环境（**修掉现在 `env-<id>` 的假值**） |
| `{{NAMESPACE}}` | 部署配置 |
| `{{CLUSTER_NAME}}` | 部署配置关联的集群 |
| `{{REGISTRY}}` | 镜像仓库地址（来自镜像仓库配置，不写死） |
| `{{HARBOR_PROJECT}}` / `{{IMAGE_NAME}}` | 应用上的字段 |
| `{{IMAGE_REPO}}` | `${REGISTRY}/${HARBOR_PROJECT}/${IMAGE_NAME}` 拼好的完整仓库 |
| `{{IMAGE_TAG}}` / `{{IMAGE_DIGEST}}` | 本次发布 |
| `{{DEPLOY_TASK_ID}}` / `{{DEPLOYED_AT}}` | 本次发布（写进注解留痕） |
| `{{BRANCH}}` / `{{COMMIT}}` | 本次构建 |

### 5.3 参数占位符（来自参数模板，可覆盖）

`{{REPLICAS}}` `{{SERVICE_PORT}}` `{{CPU_REQUEST}}` `{{CPU_LIMIT}}` `{{MEM_REQUEST}}` `{{MEM_LIMIT}}`
`{{HEALTH_PATH}}` `{{HEALTH_EXPECTED_STATUS}}` `{{HPA_MIN}}` `{{HPA_MAX}}` `{{HPA_CPU_TARGET}}`
`{{INITIAL_DELAY}}` `{{TIMEOUT_SECONDS}}` `{{BUILD_ARGS}}` `{{BUILD_PATH}}` `{{DOCKERFILE}}`

### 5.4 优先级（低 → 高）

```
模板内置默认值
  < 参数模板（项目级）
  < 参数模板（应用级）
  < 应用字段（Harbor 项目 / 镜像名 / 端口 / 健康检查）
  < 环境覆盖 application_deployments.params_override
  < 运行时注入（IMAGE_TAG 等，不允许覆盖）
```

### 5.5 渲染预览接口（必须有）

```
POST /api/deploy-templates/:id/preview
body: { project_id, application_id, environment_id, params_override? }
→ { manifest: "...", unresolved: ["CPU_REQUEST"], warnings: [...] }
```

模板编辑页右侧就是"保存 → 选应用 → 看到最终 YAML"。**没有这个，改模板等于赌**。
（现状核对：`ZebraAdmin/src/views/publish/templates/deployment.tsx` 里 `preview` 出现 0 次——
现在改模板只能等真发布才知道渲染对不对。）

---

## 6. 部署模板标准骨架

一套模板 = 多个 YAML 文档（`---` 分隔），全部占位符驱动：

```yaml
# ---------- Deployment ----------
apiVersion: apps/v1
kind: Deployment
metadata:
  name: "{{APP_CODE}}"
  namespace: "{{NAMESPACE}}"
  labels: { app: "{{APP_CODE}}", project: "{{PROJECT_CODE}}", env: "{{ENV_CODE}}" }
  annotations:
    zebraops.io/image-tag: "{{IMAGE_TAG}}"
    zebraops.io/deployed-at: "{{DEPLOYED_AT}}"
    zebraops.io/deploy-task: "{{DEPLOY_TASK_ID}}"
spec:
  replicas: {{REPLICAS}}
  selector: { matchLabels: { app: "{{APP_CODE}}" } }
  template:
    metadata: { labels: { app: "{{APP_CODE}}", env: "{{ENV_CODE}}" } }
    spec:
      containers:
        - name: app
          image: "{{IMAGE_REPO}}:{{IMAGE_TAG}}"
          imagePullPolicy: IfNotPresent
          ports: [ { containerPort: {{SERVICE_PORT}} } ]
          resources:
            requests: { cpu: "{{CPU_REQUEST}}", memory: "{{MEM_REQUEST}}" }
            limits:   { cpu: "{{CPU_LIMIT}}",   memory: "{{MEM_LIMIT}}" }
          readinessProbe:            # ← 用应用上配的健康检查
            httpGet: { path: "{{HEALTH_PATH}}", port: {{SERVICE_PORT}} }
            initialDelaySeconds: {{INITIAL_DELAY}}
            periodSeconds: 10
          livenessProbe:
            httpGet: { path: "{{HEALTH_PATH}}", port: {{SERVICE_PORT}} }
            initialDelaySeconds: 30
            periodSeconds: 20
          envFrom:
            - configMapRef: { name: "{{APP_CODE}}-config", optional: true }
            - secretRef:    { name: "{{APP_CODE}}-secret", optional: true }
---
# ---------- Service ----------
apiVersion: v1
kind: Service
metadata:
  name: "{{APP_CODE}}"
  namespace: "{{NAMESPACE}}"
spec:
  type: ClusterIP
  selector: { app: "{{APP_CODE}}" }
  ports: [ { name: http, port: {{SERVICE_PORT}}, targetPort: {{SERVICE_PORT}} } ]
---
# ---------- HPA（可整段删除，或用 ENABLE_HPA 开关控） ----------
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: "{{APP_CODE}}-hpa"
  namespace: "{{NAMESPACE}}"
spec:
  scaleTargetRef: { apiVersion: apps/v1, kind: Deployment, name: "{{APP_CODE}}" }
  minReplicas: {{HPA_MIN}}
  maxReplicas: {{HPA_MAX}}
  metrics:
    - type: Resource
      resource:
        name: cpu
        target: { type: Utilization, averageUtilization: {{HPA_CPU_TARGET}} }
```

要点：
- **`requests` 必须写**，否则 HPA 算不出利用率（我们在集群详情里已经踩到过 `missing request for cpu`）
- HPA 用 `{{HPA_MIN}}/{{HPA_MAX}}`，`ENABLE_HPA=false` 时这整段不渲染（渲染器支持"段落开关"）
- 健康检查取自应用配置，不再在模板里另写一份
- 不含 Ingress：Ingress 涉及域名/证书/网关，单独一期（已在你 11-11 待办里）

### 6.1 内置模板（按语言起步）

不做"万能模板"，做 3 套起步模板，新建项目时按 `language` 推荐：

| 模板 | 适用 | 差异点 |
|---|---|---|
| `web-python` | Python（FastAPI/Flask） | 端口 8000、`/health` |
| `web-go` | Go | 端口 8080、`/healthz` |
| `web-node` | TS/Node | 端口 3000、`/health` |

三套结构完全一样，只有默认参数不同——**参数模板负责差异，模板本体共用**。

---

## 7. 构建模板与构建参数

构建模板 = `Dockerfile` + `Jenkinsfile`，同样占位符化：

```groovy
// Jenkinsfile 片段
checkout([$class: 'GitSCM',
  branches: [[name: "{{BRANCH}}"]],
  userRemoteConfigs: [[url: "{{PROJECT_REPO_URL}}"]],
  extensions: [[$class: 'RelativeTargetDirectory', relativeTargetDir: '.']]])
sh "docker build -f {{DOCKERFILE}} -t {{IMAGE_REPO}}:{{IMAGE_TAG}} {{BUILD_ARGS}} {{BUILD_PATH}}"
sh "docker push {{IMAGE_REPO}}:{{IMAGE_TAG}}"
sh "curl -fsS {{REGISTRY}}/v2/{{HARBOR_PROJECT}}/{{IMAGE_NAME}}/tags/list | grep -q '{{IMAGE_TAG}}'"
```

构建参数模板示例（`kind=build`）：

| key | 默认 | 说明 |
|---|---|---|
| `BUILD_PATH` | `.` | 构建上下文（修掉 `repo_build_path` 全空的问题） |
| `DOCKERFILE` | `Dockerfile` | |
| `BUILD_ARGS` | `--build-arg PIP_INDEX_URL=...` | 国内源等 |
| `BRANCH` | `main` | 可被发布时的分支覆盖 |
| `JENKINS_TIMEOUT` | `40` | 与现有 40 分钟超时对齐 |

---

## 8. 后端 API 变更

### 8.1 新增

```
GET    /api/projects                    列表（含应用数、可发布状态）
POST   /api/projects                    新建（绑仓库）
GET    /api/projects/:id                详情（含应用、绑定模板、环境）
PUT    /api/projects/:id
DELETE /api/projects/:id                有应用时拒绝

GET    /api/projects/:id/applications   项目下的应用
GET    /api/param-templates?kind=build|deployment
POST   /api/param-templates
PUT    /api/param-templates/:id
POST   /api/deploy-templates/:id/preview        渲染预览（见 5.5）
POST   /api/build-templates/:id/preview         构建产物预览（Dockerfile + Jenkinsfile 渲染后）
GET    /api/deploy-tasks/:id/manifest           本次发布的最终 YAML（排查用）
```

### 8.2 调整

| 接口 | 变化 |
|---|---|
| `GET /api/applications` | 加 `project_id` 过滤；`publish_blockers` 保留并扩展（缺参数模板也进阻断） |
| `POST /api/applications` | `project_id` **必填**（现在 `repo_id` 可选，能建出无仓库的孤儿应用） |
| `GET /api/deploys/preflight` | 返回解析后的变量表 `resolved_vars` + `unresolved` |
| `POST /api/deploys` | 渲染失败一律 400，不再进队列 |

### 8.3 权限点（沿用两层体系）

新增能力：`project.create` / `project.update` / `project.delete`、
`param_template.write`、`template.preview`。
组件清单要同步加：`publish_projects`、`publish_project_detail`、`publish_param_template`。

---

## 9. 迁移方案（现有数据怎么办）

现有量很小（9 项目 / 2 应用 / 2 部署配置 / 1 构建模板 / 2 部署模板），可以一次迁完，但**上线顺序不能错**。

| 步骤 | 动作 | 回滚方式 |
|---|---|---|
| M1 | 建 `projects` 表，`repos` 9 条全量搬过去（id 保持一致） | 表还在，回滚只删新表 |
| M2 | `applications` 加 `project_id`，按 `repo_id` 回填；双写期写入两列 | 保留 `repo_id`，随时可回 |
| M3 | 现有 2 个部署模板**不改**，先把占位符引擎做出来，老模板走兼容路径（只认 4 个老占位符） | 引擎带开关 `TEMPLATE_ENGINE=v1/v2` |
| M4 | 建 3 套标准模板 + 3 套参数模板，用「演示应用」做灰度（先预览、再 dev 发布、再预发） | 让应用切回旧模板即可 |
| M5 | 其余项目逐个接（每个项目先补 `build_path`、Harbor 项目、镜像名，再预览，再发） | 单项目粒度回退 |
| M6 | 全部切完，删 `applications.repo_id`、`repos` 表降级为「项目仓库」（或直接下线） | 已备份 |

**不迁的东西**：历史 `deploy_tasks` 一条不改（`rendered_manifest` 为空就为空，表示"旧引擎产物"）。

---

## 10. 分期落地 + 验收

### P0 信息架构（1 天）
- `projects` 表 + 迁移 + 项目 CRUD
- 菜单改造：项目管理变一级、删项目列表、应用移入项目详情
- 应用创建强制 `project_id`

**验收**：`/publish/projects` 列出 9 个项目；点进「演示应用」所属项目能看到应用；直接访问老路径 `/publish/repos` 跳转到新页并提示"已并入项目管理"。

### P1 占位符引擎 + 参数模板（2 天）
- 占位符解析（内置 + 参数 + 覆盖）、优先级、未解析阻断
- 参数模板 CRUD + 绑定（项目/应用/环境覆盖）
- 预览接口 + 模板编辑页实时预览

**验收**：拿一个模板故意写 `{{NOT_EXIST}}`，预览报"未解析"；把 `REPLICAS` 从参数模板改成 3，预览 YAML 里 `replicas: 3`；环境覆盖成 1，预览变 1。

### P2 标准模板 + 真发布（2 天）
- 3 套语言模板 + 3 套参数模板
- 演示应用切新模板：dev 发布 → 回滚 → 预发发布
- 验证集群里真的出现 `Service` / `HPA` / `requests` / 探针

**验收**：`kubectl get deploy,svc,hpa` 三样都在；Pod 的 `resources.requests` 与参数模板一致；删掉 HPA 那段能靠参数开关关掉；发布失败的报错能直接说是哪个占位符。

### P3 收尾（1 天）
- 其余 8 个项目补齐配置（需要你提供 Harbor 项目名 / 镜像名 / 端口）
- 删旧路径与旧字段、系统地图与功能清单重生成、小马工具目录同步
- 文档：README + TESTING + 本方案状态改"已实施"

---

## 11. 风险与取舍

| 风险 | 处理 |
|---|---|
| 迁移中断正在跑的发布 | 迁移窗口选无发布时；M3 的引擎开关保证老模板行为不变 |
| 模板改错导致全线发布失败 | 强制先预览；模板有历史版本 + 一键回滚（`deployment_template_histories` 已存在，接上 UI 即可） |
| 占位符写错（大小写/拼写） | 渲染即校验；编辑器给占位符自动补全 |
| 参数模板被误改影响所有应用 | 参数模板有版本号；改完提示"影响 N 个应用"，并支持从环境覆盖回滚 |
| 一个项目多仓库 | P0 不做，`projects` 预留 `git_server_id/repo_url`；真要多仓库再拆 `project_repos` |
| 模板过度灵活变成"人人自己写 YAML" | 只允许编辑容器段与参数，`kind/metadata.name/selector` 由系统拼，避免把 app 名改坏 |

**明确不做**：Ingress（另开）、金丝雀/蓝绿、审批流改造、跨集群多活、模板市场。

---

## 12. 需要你拍板的 4 件事

1. **项目和仓库的关系**：P0 按"一个项目一个仓库"（现有数据能直接迁），还是要一开始就支持"一个项目多仓库"？
2. **应用能不能跨项目搬**：允许改 `project_id`（方便重组），还是建了就固定（数据更干净）？
3. **环境是全局的还是项目级的**：现在是全局 3 个（开发/预发/生产）。如果某些项目只有 dev，是否要允许项目自定义环境？
4. **待办服务（repo 1）怎么处理**：绑 `zebra-demo-build` + Harbor `zebraops` + 镜像 `todo-service` 修通，还是当作废弃项目删掉？

---

## 附：本方案的证据来源

- 占位符只有 4 个：`ZebraCICD/internal/service/deployService.go:719-742`
- 模板硬编码镜像地址：`deployment_templates.id=1.content`
- 构建模板硬编码仓库地址：`build_templates.id=1.pipeline`
- 应用挂仓库、无项目层：`applications.repo_id`（`applicationModel.go:28`）
- 模板缺失导致发不出去：`deployPreflight.go:81`（`no build template found for repo N`）
- 现有数据量：`zebra_cicd` 库实测（9/2/3/1/2/2）
