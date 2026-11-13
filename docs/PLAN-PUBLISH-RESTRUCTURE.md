# 发布系统改造方案：项目 → 应用 → 环境，模板占位符化

> 状态：**P0–P3 已实施**（源码构建 + 标准模板 + 条件开关均已实跑通过）　日期：2026-11-11　范围：ZebraCICD + ZebraAdmin 发布中心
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
| 1 | 菜单只有构建任务、项目列表 | 发布中心只留两项；应用管理、模板、环境都不再占顶级菜单 |
| 2 | 项目列表操作列只有编辑、详情、删除 | 列表轻量；重活全部收进详情页 |
| 3 | 点详情新开页面，上面仓库基础信息，下面多个应用 | `/publish/projects/:id`：上卡片 + 下应用表 |
| 4 | 对应用 CRUD，操作列有部署配置、编辑、删除 | 应用增删改在项目详情内完成；「部署配置」按环境维护 |
| 5 | 模板公用变量拆成占位符，增加构建参数/部署参数模板 | 占位符引擎 + **参数模板**（可复用键值集） |
| 6 | 部署模板基础包含服务、HPA、健康检查、requests/limits | 标准骨架模板，占位符驱动 |

---

## 3. 目标信息架构（按你的最新口径定稿）

### 3.1 菜单

```
发布中心
├─ 构建任务        /publish/tasks
├─ 项目列表        /publish/projects          ← 项目（= 仓库），操作列只有 编辑/详情/删除
│  └─ 项目详情      /publish/projects/:id       ← 点「详情」新开页面
├─ 模板配置        （分组）
│  ├─ 构建模板      /publish/templates/build
│  ├─ 部署模板      /publish/templates/deployment
│  ├─ 构建参数      /publish/templates/params/build        ← 新增
│  └─ 部署参数      /publish/templates/params/deployment   ← 新增
└─ 环境配置        /publish/config/env         ← 环境列表，保留
```

变化点（相对现在）：
- 「项目管理」分组拆掉：里面的「项目列表」升级为一级菜单「项目列表」，**「应用管理」子菜单取消**（应用进项目详情）
- 「模板配置」保留，并新增「构建参数 / 部署参数」两个子项
- 「环境配置」保留，作为环境列表（不并入别处）

### 3.2 项目列表页

| 列 | 内容 |
|---|---|
| 项目名称 | 中文名 + 英文标识 |
| 仓库地址 | 可复制，hover 显示完整 URL |
| 语言 | python / go / typescript |
| 应用数 | 基于该项目创建的应用个数，点击可跳详情 |
| 创建时间 | |
| 操作 | **编辑 / 详情 / 删除**（只有这三个） |

删除约束：项目下有应用时拒绝删除，提示「先删除项目下的 N 个应用」。

### 3.3 项目详情页（新开页面）

路由 `/publish/projects/:id`，上下两段：

```
┌─ 项目基础信息（卡片，来自仓库登记字段）────────────────┐
│ 名称 / 英文标识 / 仓库编号 / Git 地址 / 语言 / 平台      │
│ 默认分支 / 构建路径 / 构建模板 / 部署模板 / 负责人 / 描述 │
│ 右侧：编辑（改仓库信息与默认模板）                        │
└───────────────────────────────────────┘
┌─ 基于本仓库创建的应用 ────────────────────────────────┐
│ [+ 新建应用]                                            │
│ 应用名称 | 英文标识 | 镜像 | 端口 | 环境数 | 操作        │
│ 操作：部署配置 / 编辑 / 删除                             │
└───────────────────────────────────────┘
```

- **应用只能从这里建**：`project_id` 由页面带入，用户不选项目（修掉现在"能建出无仓库孤儿应用"的问题）
- 应用列表的「操作」只有 **部署配置 / 编辑 / 删除** 三个
- 删除应用：连带删除它的应用×环境配置，历史发布任务保留（任务里存了当时的镜像与清单）

### 3.4 部署配置（应用的第 4 个动作，抽屉或子页）

「部署配置」= 这个应用在各环境怎么发。一个环境一行：

| 列 | 说明 |
|---|---|
| 环境 | 开发 / 预发 / 生产 |
| K8s 集群 | 下拉，来自基础设施里的集群 |
| 命名空间 | |
| 构建模板 / 部署模板 | 留空则用项目默认，再留空用仓库第一个（沿用现有回退逻辑） |
| 参数档 | 选好的参数模板，例如「标准资源档」 |
| 副本 / 资源 | 只读展示解析后的值，hover 显示来自哪一层（参数档 or 环境覆盖） |
| 开关 | 全量 Pod 健康检查 / 失败自动回滚（已有，默认关） |
| 操作 | 编辑 / 删除 |

环境本身不在这里新建——环境是全局的三条（开发/预发/生产），这里是"给某环境配一套部署参数"。

### 3.5 下钻路径

```
项目（= 一个代码仓库）
 └─ 应用（可部署的服务，N 个）
     └─ 环境（全局 3 个）→ 部署配置（集群、命名空间、模板、参数档、开关）
```

### 3.6 模板配置与环境列表的位置

两者**都留在发布中心**，不挪到系统设置：

- 「模板配置」管：构建模板 / 部署模板 / 构建参数 / 部署参数 —— 这些是跨项目共用的公共资产
- 「环境配置」管：环境列表（开发 / 预发 / 生产）—— 部署配置里选环境时用

理由：模板与环境的改动能立刻影响发布行为，放在发布中心同一层级，排障时不用跨模块翻。

---

## 4. 数据模型改造

### 4.1 不新建表：`repos` 就是「项目」

按你定的口径，"项目列表"展示的就是仓库，项目详情上半段是仓库基础信息——**所以项目 = 现有 `repos` 表，不另建 `projects`**。
这样 P0 只需加列，不搬数据、不改代码里的 `repo_id`。

```sql
ALTER TABLE repos
  ADD COLUMN default_branch      VARCHAR(100) DEFAULT 'main',
  ADD COLUMN build_template_id      BIGINT REFERENCES build_templates(id),      -- 项目默认构建模板
  ADD COLUMN deployment_template_id BIGINT REFERENCES deployment_templates(id), -- 项目默认部署模板
  ADD COLUMN build_param_template_id      BIGINT REFERENCES param_templates(id),
  ADD COLUMN deployment_param_template_id BIGINT REFERENCES param_templates(id);
```

现有的 `repo_templates` / `repo_deployment_templates` 关联表保留（多模板可选），
新列表示"默认用哪个"，解析顺序：**应用×环境配置 → 应用 → 项目默认 → 关联表第一个**。

`repos.repo_build_path` 现在 9 条全空，改成真正参与渲染的 `{{BUILD_PATH}}`（空则按 `.`）。

### 4.2 `applications` 归属收紧

```sql
-- 应用必须属于一个项目（现在 repo_id 可空，能建出孤儿应用）
UPDATE applications SET repo_id = (SELECT min(id) FROM repos) WHERE repo_id IS NULL;
ALTER TABLE applications ALTER COLUMN repo_id SET NOT NULL;
```

新增字段（现在缺，模板要用）：

```sql
ALTER TABLE applications
  ADD COLUMN service_port      INT,                                  -- 容器端口（现在写死在模板里）
  ADD COLUMN health_check_path VARCHAR(255) DEFAULT '/health',
  ADD COLUMN health_check_type VARCHAR(20)  DEFAULT 'http';
```

> 命名约定：**库里还叫 `repo_id`，界面与文档统一叫"项目"**。改字段名要动 30+ 处引用且收益为零，不做。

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
| 项目 | `repos.*_param_template_id` | 同项目下所有应用默认用哪套参数 |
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

探针六件套（标准模板默认值：liveness 走 tcpSocket、readiness 走 httpGet）：
`{{LIVENESS_INITIAL_DELAY}}`=300 `{{LIVENESS_PERIOD}}`=5 `{{LIVENESS_TIMEOUT}}`=2 `{{LIVENESS_FAILURE}}`=10 `{{LIVENESS_SUCCESS}}`=1
`{{READINESS_INITIAL_DELAY}}`=30 `{{READINESS_PERIOD}}`=5 `{{READINESS_TIMEOUT}}`=2 `{{READINESS_FAILURE}}`=10 `{{READINESS_SUCCESS}}`=1

`SERVICE_PORT` 取应用上的监听端口（未配则 3000），`HEALTH_PATH` 取应用健康检查路径（未配则 /healthy）。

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
            initialDelaySeconds: {{READINESS_INITIAL_DELAY}}
            periodSeconds: {{READINESS_PERIOD}}
            timeoutSeconds: {{READINESS_TIMEOUT}}
            failureThreshold: {{READINESS_FAILURE}}
            successThreshold: {{READINESS_SUCCESS}}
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

复用现有 `/api/repos`（语义即"项目"），只补聚合与校验；新增的只有参数模板与预览。

```
GET    /api/repos?with_apps=1            项目列表：追加 app_count、has_build_template、publish_blockers
GET    /api/repos/:id/detail             项目详情聚合：仓库基础信息 + 应用列表 + 默认模板（详情页一次请求拿全）
DELETE /api/repos/:id                    有应用时 409：「先删除项目下的 N 个应用」

GET    /api/repos/:id/applications       项目下的应用（等价 /api/applications?repo_id=）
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

项目增删改沿用仓库已有的权限点（`POST/PUT/DELETE /api/repos`），不新造 `project.*`。
新增能力：`param_template.write`、`template.preview`。
组件清单要同步加：`publish_repos`（已存在，改标题为"项目列表"）、`publish_project_detail`（新）、`publish_param_template`（新）。

---

## 9. 迁移方案（现有数据怎么办）

现有量很小（9 项目 / 2 应用 / 2 部署配置 / 1 构建模板 / 2 部署模板），可以一次迁完，但**上线顺序不能错**。

| 步骤 | 动作 | 回滚方式 |
|---|---|---|
| M1 | `repos` 加默认模板/分支/参数档列；`applications.repo_id` 回填并改 NOT NULL | 加列可回退（`DROP COLUMN`） |
| M2 | 菜单改造：发布中心只留「构建任务 / 项目列表」；应用管理入口收进项目详情 | 菜单是配置，切回即恢复 |
| M3 | 现有 2 个部署模板**不改**，先做占位符引擎，老模板走兼容路径（只认 4 个老占位符） | 引擎开关 `TEMPLATE_ENGINE=v1/v2` |
| M4 | 建 3 套标准模板 + 3 套参数模板，用「演示应用」灰度（先预览、再 dev 发布、再预发） | 让应用切回旧模板 |
| M5 | 其余项目逐个接（补 `build_path`、Harbor 项目、镜像名、端口，再预览，再发） | 单项目粒度回退 |
| M6 | 收尾：清理测试模板（id=3 `multi-kind-e2e`）、旧菜单与旧路由重定向、系统地图重生成 | 已备份 |

**不迁的东西**：历史 `deploy_tasks` 一条不改（`rendered_manifest` 为空就为空，表示"旧引擎产物"）。

---

## 10. 分期落地 + 验收

### P0 信息架构（1 天）
- `repos` 加默认模板/参数档列；`applications.repo_id` 收紧为必填
- 菜单改造：构建任务 / 项目列表 / 模板配置（+构建参数、部署参数）/ 环境配置
- 项目列表：操作列只有 **编辑 / 详情 / 删除**；「详情」新开 `/publish/projects/:id`
- 项目详情：上半段仓库基础信息 + 下半段应用列表（操作：**部署配置 / 编辑 / 删除**）

**验收**：项目列表 9 行、操作列 3 个；点详情新开页面，上方显示仓库地址/语言/默认模板，下方显示「演示应用」；
在该页新建应用自动带上项目，`repo_id` 不再需要手选；有应用的项目删除时被拒绝；
老路径 `/publish/applications` 跳转到对应项目详情或提示"应用已并入项目详情"。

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
| 一个项目多仓库 | 现在 1 项目 = 1 仓库（`repos` 表 1:1）。真要多仓库再拆 `project_repos` 关联表，本方案不预留字段 |
| 模板过度灵活变成"人人自己写 YAML" | 只允许编辑容器段与参数，`kind/metadata.name/selector` 由系统拼，避免把 app 名改坏 |

**明确不做**：Ingress（另开）、金丝雀/蓝绿、审批流改造、跨集群多活、模板市场。

---

## 12. 已拍板的决策（2026-11-11）

| 问题 | 决定 | 落地方式 |
|---|---|---|
| 应用能否跨项目搬 | **不能** | 应用创建后 `repo_id` 不可改；API 不接受改 repo_id |
| 环境范围 | **全局三条**（开发/预发/生产） | 环境仍在「环境配置」统一维护；**项目配哪些环境是项目自己的事**，部署配置按需只配部分环境 |
| 待办服务（repo 1） | **删掉** | 已删：先删应用 1，再删项目 1；现剩 8 个项目、1 个有应用（演示应用） |
| 参数档粒度 | **应用级 + 环境改单个键** | 应用绑参数模板；`application_deployments.params_override` 只覆盖要动的键 |

### P0 实施结果（已验证）

| 项 | 状态 | 证据 |
|---|---|---|
| 菜单：构建任务 / 项目列表 / 模板配置 / 环境配置 | ✅ | 侧边栏已无「项目管理」「应用管理」 |
| 项目列表操作列 = 编辑 / 详情 / 删除 | ✅ | 浏览器实测 8 行、列含「应用数」「仓库地址」 |
| 详情新开页面 `/publish/projects/:id` | ✅ | 上半仓库信息（含默认模板）、下半应用表（部署配置/编辑/删除） |
| 应用只能从项目里建 | ✅ | `POST /api/applications` 不带 repo_id → 「应用必须属于一个项目」 |
| 有应用的项目不许删 | ✅ | `DELETE /api/repos/2` → 「项目下还有 1 个应用，请先在项目详情里删除应用」 |
| 待办服务删除 | ✅ | 项目数 9 → 8，无「待办服务」 |
| 老路径兼容 | ✅ | `/publish/repos`、`/publish/applications`、`/publish/project` 全部重定向 |

新增接口：`GET /api/repos/:id/detail`（仓库信息 + 应用列表，一次请求）；
项目列表追加 `app_count`、`build_template_name`、`deployment_template_name`。

### P1 实施结果（已验证）

| 项 | 状态 | 证据 |
|---|---|---|
| 占位符引擎 v2 | ✅ | 内置 24 个变量（项目/应用/环境/集群/registry/IMAGE_REPO/端口/探针/digest…） |
| `{{ENV_NAME}}` 修真值 | ✅ | 渲染结果 `env: "开发环境"`（v1 是 `env-2`） |
| 参数模板 CRUD | ✅ | `GET/POST/PUT/DELETE /api/param-templates`，键名/类型/重名校验 |
| 三级参数（项目 → 应用 → 环境覆盖） | ✅ | 实测 replicas 2 → 环境覆盖 1 生效；库内 `params_override` 持久化 |
| 渲染预览返回 manifest + unresolved | ✅ | 故意写 `{{NOT_EXIST_KEY}}` → `unresolved: ["NOT_EXIST_KEY"]` |
| 参数模板页（构建/部署） | ✅ | 浏览器实测列表显示「标准资源档」「REPLICAS=2」 |
| 部署模板页「渲染预览」 | ✅ | 弹窗可开，选应用+环境出 YAML |
| 应用绑参数档 / 环境覆盖编辑 UI | ✅ | 项目详情页应用弹窗、环境配置弹窗 |
| 模板保存校验支持任意占位符 | ✅ | 按类型给样本值（数字/资源量/字符串），否则含 `{{REPLICAS}}` 的模板存不进去 |

**修掉的隐藏 bug**：应用×环境配置用 GORM `Save` 整行保存时，`deployment_template_id` 与
`params_override` 写不进库（响应里看着成功）。改成显式 `Updates(map)` 后正常。

### P2 实施结果（已验证）

| 项 | 状态 | 证据 |
|---|---|---|
| 标准骨架模板 | ✅ | `tpl-standard-skeleton`：Deployment + Service + HPA + readiness/liveness + requests/limits + 部署注解 |
| 三套语言构建模板 | ✅ | `web-python-build` / `web-go-build` / `web-node-build`（Dockerfile + 占位符 Jenkinsfile） |
| 参数档 | ✅ | 标准资源档 / 小规格档；Python / Go / Node 构建参数各一套 |
| **Deployment 整份 SSA** | ✅ | 修掉「模板写 requests=200m、集群里还是 10m」：旧实现只提交部分字段 |
| 镜像拉取地址 | ✅ | `ImageRepository.pull_url`；实测推送 `zebra-registry:5000`、集群拉取 `172.19.0.1:5000` |
| 构建参数进 Jenkins | ✅ | config.xml 里出现 `<name>BUILD_PATH</name>`；单测覆盖参数注入 |
| 灰度真发布 | ✅ | 任务 #68 发布 SUCCESS、#70 回滚 SUCCESS；集群实测见下 |

**集群实测（kind，default）**：

```
Deployment zebra-demo  replicas=2  requests={cpu:200m, memory:256Mi}  limits={cpu:1, memory:512Mi}
                       readinessProbe=/health
Service      zebra-demo  ClusterIP  8000/TCP
HPA          zebra-demo-hpa  cpu 0%/70%  min2 max6  ← requests 有了，HPA 才能算出利用率
Pod          requests={cpu:200m, memory:256Mi}  probe=/health
注解          zebraops.io/image-tag / image-digest / deployed-at / deploy-task
```

**顺带修的两个坑**：

- `{{ENV_NAME}}` 是中文「开发环境」，写进 k8s label 会被 API Server 拒（`Invalid value`）。新增 `ENV_CODE`（dev/test/prod）给 label 用，可读名放注解。
- `gvrForKind` 原来没登记 deployment（因为它走专用路径），切整份 SSA 后直接报「不支持的资源类型」。

### P3 实施结果（已验证）

| 项 | 状态 | 证据 |
|---|---|---|
| 条件段 `{{#IF KEY}}…{{/IF}}` | ✅ | `ENABLE_HPA=false` → 清单无 HPA、Service 仍在；恢复后 HPA 回来 |
| Jenkins 配置每次刷新 | ✅ | 模板改双引号后 Job 同步更新，构建从 Bad substitution 变 SUCCESS |
| 触发时传构建参数 | ✅ | Jenkins 日志：`docker build -f Dockerfile -t localhost:5000/… --build-arg PIP_INDEX_URL=… .` |
| 镜像仓库三地址 | ✅ | url `zebra-registry:5000` / push `localhost:5000` / pull `172.19.0.1:5000` |
| 环境覆盖键值对编辑 | ✅ | 项目详情 → 部署配置 → 环境级参数覆盖（key/value 行，不再手写 JSON） |
| 删除旧 apply 实现 | ✅ | 只剩 `prepareDeploymentObject` + 整份 SSA，单测同步改造 |
| **源码构建真跑通** | ✅ | 任务 #79 SUCCESS（构建→推送→部署→健康检查），Pod 镜像 `20261111223847` |

**这一轮抓到四个只有真跑才会暴露的问题**：

1. **Jenkins 只在 Job 不存在时生成 config.xml** → 模板改了、已存在的 Job 永远不更新。
2. **`Content-Type: application/xml` 不带 charset** → Jenkins 按 ISO-8859-1 解码，
   CDATA 里的中文/箭头被判非法 XML 字符，返回 500「Failed to process config.xml」。
   同一条请求带 `charset=utf-8` 是 200。
3. **Groovy 单引号不插值** → `sh '…${params.BUILD_PATH}'` 原样传给 sh，报 Bad substitution，必须用双引号。
4. **yaml 解析出的 int 让 DeepCopy panic** → `prepareDeploymentObject` 入口先 `toJSONCompatibleMap`。

### P4 收尾（已验证）

| 项 | 状态 | 证据 |
|---|---|---|
| 条件段 `{{#ELSE}}` | ✅ | 真值走 then、假值/缺省走 else，单测覆盖 |
| 构建凭据修复 | ✅ | Jenkins 里 `gitlab-pat` 是旧 token（对 zebra-cicd 无权限）；已用 `.env` 的当前 PAT 覆盖，Web 回读 200 |
| ZebraCICD 自构建 | ✅ | 补 `Dockerfile` + `.dockerignore` 后，Jenkins 构建 SUCCESS，镜像 `zebra-cicd:20261111232753` 已推送 |
| 老模板清理 | ✅ | `todo-service-deploy`(1)、`multi-kind-e2e`(3) 已删，只剩 `tpl-standard-skeleton` |
| 模板历史回滚 | ✅ | 历史抽屉新增「回滚」按钮；实测把 #24 写回，`progressDeadlineSeconds` 消失、HPA 段保留 |

**遗留（都不阻塞）**：

1. **ZebraCICD 镜像能构建、不能自部署**：容器缺 PG/Redis 等运行配置，发到 kind 会 CrashLoopBackOff。
   应用已删除，等有完整部署配置（ConfigMap/Secret）再接。
2. 历史快照存的是「改动后」的内容，回滚时选上一版更直观；UI 可以在列表里标注「当前版本」。
3. 构建机与平台的镜像地址靠三个字段区分（url / push_url / pull_url），换环境时要记得一起改。

---

## 附：本方案的证据来源

- 占位符只有 4 个：`ZebraCICD/internal/service/deployService.go:719-742`
- `{{ENV_NAME}}` 渲染成 `env-<id>`：同上第 741 行
- 模板硬编码镜像地址：`deployment_templates.id=1.content`（526 字节，无 Service/探针/资源/HPA）
- 构建模板硬编码仓库地址：`build_templates.id=1.pipeline`
- 应用挂仓库、无项目层：`applications.repo_id`（`applicationModel.go:28`），可空
- 模板缺失导致发不出去：`deployPreflight.go:81`（`no build template found for repo N`）
- 模板编辑页无预览：`ZebraAdmin/src/views/publish/templates/deployment.tsx` 中 `preview` 出现 0 次
- 现有数据量：`zebra_cicd` 实测（repos 9 / applications 2 / environments 3 / build_templates 1 / deployment_templates 2 / application_deployments 2 / repo_templates 1 / repo_deployment_templates 1）
- `repos.repo_build_path` 9 条全空
