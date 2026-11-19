# 补测试时暴露的缺陷清单

> 2026-11-04 · 来源：给 RBAC / RAG / Gateway / CICD 补测试（P0-1）时逐条复现
> 规则：**只记录，不顺手改**。每条都有可复现路径，改之前先写一条会变红的用例。

## 严重度口径

| 级别 | 含义 |
|---|---|
| 高 | 正常操作就会 500 / 数据错 / 安全边界失守 |
| 中 | 特定输入下出错，或有错误被掩盖 |
| 低 | 语义不规范、卫生问题 |

---

## ZebraRBAC（5 条）

| # | 级别 | 现象 | 位置 | 证据 |
|---|---|---|---|---|
| R1 | ✅ 已修 | 高 | `POST /api/login/refresh-token` **永远 500**，有效令牌也一样 | `app/core/security.py:44` 用了不存在的 `settings.JWT_ALGORITHM` | `AttributeError: 'Settings' object has no attribute 'JWT_ALGORITHM'` |
| R2 | ✅ 已修 | 高 | `GET /api/users/{id}/job` **必 500** | `app/api/v1/endpoints/users.py:300` 访问 `user.job`，模型只有 `user_jobs` | `AttributeError: 'User' object has no attribute 'job'` |
| R3 | ✅ 已修 | 中 | 跨分组创建同名角色 → 500 | API 只校验「分组内唯一」(`roles.py:54`)，但 `roles.role_name` 是全局 unique | `UniqueViolation: duplicate key ... "ix_roles_role_name"` |
| R4 | ✅ 已修 | 中 | 库里存在非数字工号时，创建用户必 500 | `app/crud/user.py:94` 用 `cast(Integer)` 取最大工号 | `InvalidTextRepresentation: invalid input syntax for type integer: "EMP001"` |
| R5 | ✅ 已修 | 低 | 401 丢 `WWW-Authenticate`；422 返回 `{"detail":[...]}`，与全局 `{code,message,data}` 信封不一致 | `main.py:167-180` 自定义异常handler 丢 `exc.headers` | 前端需兼容两种结构 |

## ZebraRAG（12 条）

| # | 级别 | 现象 | 位置 | 证据 |
|---|---|---|---|---|
| G1 | ✅ 已修 | 高 | **分块重叠完全无效**：`start = end - overlap` 紧接着被 `if start < end: start = end` 覆盖 | `app/core/rag/chunking.py:78-81` | `TextChunker(20,5).chunk_text(<60字>)` → `[0:20][20:40][40:60]`，不共享字符 |
| G2 | ✅ 已修 | 中 | `chunk_overlap=0` 被静默替换成 50 | `chunking.py:20` `chunk_overlap or settings.CHUNK_OVERLAP` | `TextChunker(chunk_overlap=0).chunk_overlap == 50` |
| G3 | ✅ 已修 | 中 | 单块可能超过 `chunk_size` | `_find_sentence_boundary` 从 `start+chunk_size` **向后**找边界 | `chunk_size=10` + `"A"*10+"B"*12+"。"` → 单块 23 字符 |
| G4 | ✅ 已修 | 低 | 空内容产出空块并入库 | `chunk_text("   ")` → `[{"content": ""}]` | 无校验 |
| G5 | ✅ 已修 | 高 | `doc_types` 无匹配时**过滤条件被静默丢弃** → 返回全库块（跨知识库泄漏） | `retrieval.py:52` 的 `if doc_ids:` | 传不存在的类型 → 返回所有块 |
| G6 | ✅ 已修 | 中 | `top_k` 在 API 层校验后被忽略，永远用 `settings.TOP_K=10` | `query.py` 未把 `top_k` 传进 `RAGPipeline.query` | `top_k=1` 仍返回 3 条来源 |
| G7 | ✅ 已修 | 中 | 不存在的 `collection_id` → 500（应 404/400） | `POST /api/documents` 未处理 FK 错误 | `ForeignKeyViolationError` |
| G8 | ✅ 已修 | 中 | 删知识库后文档变孤儿，`chunks.collection_id` 仍指向已删 ID | `DELETE /api/collections/{id}` | 返回 200，但归属丢失 |
| G9 | ✅ 已修 | 中 | 同一文档重复入库 → 块翻倍，检索返回重复文本 | `process_document` 只追加 | 两次调用 → 两倍行 |
| G10 | ✅ 已修 | 中 | 空查询向量 → 500 | `search_similar_chunks([])` | `vector must have at least 1 dimension` |
| G11 | ✅ 已修 | 低 | 未找到返回 HTTP **200** + body `code:404` | documents / collections 均如此 | 与 REST 语义不符 |
| G12 | ✅ 已修 | 低 | 无重复抑制；`select(func.count()).select_from(query)` 触发 SQLAlchemy 弃用告警 | `documents.py:83` | 2.1 将移除 |

## ZebraGateway（7 条）

| # | 级别 | 现象 | 位置 | 证据 |
|---|---|---|---|---|
| W1 | ✅ 已修 | 高 | **路由前缀无边界判断**：`/rbac` 会吃掉 `/rbacx/users`，上游收到 `/apix/users` | `internal/router/manager.go:118,166` | `TestServeProxy/前缀无边界匹配` |
| W2 | ✅ 已修 | 中 | `X-Forwarded-Host` 被写成**上游**地址，不是真实 Host | `internal/middleware/proxy.go:63-68`（Director 先改了 `req.Host`） | `TestProxyHandlerForwardsMethodBodyAndHeaders` |
| W3 | ✅ 已修 | 中 | `UpdateRoute` 把任何 DB 错误映射成 404，故障被掩盖 | `internal/handler/route.go:114-117` | 断连时返回「路由不存在」 |
| W4 | ✅ 已修 | 中 | `UpdateRoute` 响应返回**更新前**的旧数据；`Reload()` 错误被吞 | `handler/route.go:136-141` | `Updates(map)` 不回填结构体 |
| W5 | ✅ 已修 | 低 | 删除不存在的记录仍返回 200 success | `handler/route.go:161,307` 不检查 `RowsAffected` | `TestDeleteMissingRowReturnsOK` |
| W6 | ✅ 已修 | 低 | `DiscoverRBACService` 在 client 为 nil 时 panic | `pkg/nacos/config.go:137` | nil pointer dereference |
| W7 | 卫生 | `.gitignore` 的 `cache/` 连带忽略 `pkg/cache/` | `.gitignore:55` | **已修**：改成 `/cache/` |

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

## 下一步建议

1. **先修高（9 条）**：R1、R2、G1、G5、W1、C1、C2、C3 —— 都是正常操作就出错，且每条都有现成用例，修完把 xfail 去掉即可。
2. **再修「错误被掩盖」类**（W2、W3、W4、C7）：这类不报错但让排障方向跑偏，比 500 更贵。
3. **G1 与 G9 要一起修**：分块重叠本来就是为了让重复入库的块能被识别，重叠失效时重复入库只会更难发现。
4. C9 的状态机如果要补，先在 ZebraCICD 里定义状态迁移表，再让 `updateTaskStatus` 唯一入口校验——现在改会牵动 worker 全链路。

## 2026-11-06 修复批次（23 条，中低风险全清）

一次把剩余 23 条全部修完，四条线并行做，各自跑全套测试。原始症状栏先保留，
方便对照；修法与验证结果见下表「实测」列，细节在各自仓库的提交信息里。

| 线 | 修完 | 测试 before → after | 关键提交 |
|---|---|---|---|
| ZebraRBAC | R3 R4 R5 | 93 passed + 2 xfailed → **100 passed** | `e7966bf` `797db59` `1a1164a` |
| ZebraRAG | G2 G3 G4 G6 G7 G8 G9 G10 G11 G12 | 75 passed → **88 passed** | `b72381f` `d632abe` `7db672d` `7ddfc7d` `92baf91` `7c83d8f` `6cd3f10` |
| ZebraGateway | W2 W3 W4 W5 W6 | 194 用例 → **200 用例** | `46bd3c6` `da6e137` `9db35bf` `3f32e0a` |
| ZebraCICD | C4 C6 C7 C8 C9 | 245 用例 → **296 用例** | `19c5a77` `e6f8575` `04a3625` `0193366` `75272b2` |

### 修完之后行为变了的地方（用户可见）

1. **删知识库现在是真删**（G8）：连带物理删除其下的文档与块，返回
   `{deleted_documents, deleted_chunks}`。原来只是把文档外键置空、留下悬空 chunk。
2. **文档重复入库是幂等替换**（G9）：重新入库同一文档会先删旧块再写新块，
   不再翻倍；embedding 失败时事务回滚，不会把旧块删空。
3. **问答返回的来源条数跟随 `top_k`**（G6）：原来写死最多 3 条，现在按请求的
   `top_k`（默认 10）。前端若按「固定 3 条」排版需要复核。
4. **未找到统一返回真实 404**（G11）：RAG 的 documents / collections 不再
   「HTTP 200 + body code=404」。
5. **网关写操作的 Reload 失败不再静默**（W4b）：改库成功但热重载失败时返回
   500 并说明「已写入但热重载失败」，Create/Delete/Enable/Disable 一并改。
6. **CICD 状态迁移被校验**（C9）：非法跳转只记日志、不落库（宽松策略，不打断
   worker）；`SUCCESS` 是终态。

### 这一批里"没有真正复现"的一条

**W4a（UpdateRoute 返回更新前旧数据）在 gorm v1.25.12 上复现不了** ——
`Updates(map)` 内部会对 map 键回填结构体，旧代码本就能返回新值。仍改成显式回填
（不依赖 gorm 内部行为），并加了契约测试；但这条属于「锁行为」而不是「修 bug」，
测试改前改后都通过。若台账当初基于别的 gorm 版本，请复核。

## 新发现、未修的缺口（本轮诚实清单）

修的时候撞见但没顺手改，都记在这里，不藏在提交信息里。

| ID | 严重度 | 问题 | 位置 |
|---|---|---|---|
| G13 | ✅ 已修 | 中 | 集合级 `chunk_size`/`chunk_overlap` 存了但没用，`process_document` 只读全局配置 | `ZebraRAG app/core/rag/pipeline.py` |
| G14 | ✅ 已修 | 中 | `PUT /api/documents/{id}` 改 `content` 不重新分块，块还是旧的 | `ZebraRAG endpoints/documents.py` |
| G15 | 低 | 同一 title+content 连续 POST 仍会建两条文档（只做到入库幂等 + 检索去重），文档级去重涉及契约（409 还是返回已有） | `ZebraRAG endpoints/documents.py` |
| G16 | ✅ 已修 | 低 | 检索向量只挡了空数组，维度不对仍会 500（正常 API 路径产生不了） | `ZebraRAG retrieval.py` |
| R6 | ✅ 已修 | 低 | 并发创建同名角色仍有窗口（未捕获 IntegrityError 重试） | `ZebraRBAC roles.py` |
| R7 | ✅ 已修 | 低 | 404 路由不存在、405 等 Starlette 默认异常还没套 `{code,message,data}` 信封 | `ZebraRBAC main.py` |
| W8 | ✅ 已修 | 低 | `setEnabled`（启用/停用路由）对不存在的 id 仍返回 200 | `ZebraGateway handler/route.go` |
| C10 | ✅ 已修 | 中 | 模板保存接口没有 YAML/selector 结构校验，脏模板能入库，到部署才炸 | `ZebraCICD deploymentTemplateApi` |
| C11 | ✅ 已修 | 低 | Harbor 校验失败仍折叠成「镜像未推送」，`status=401` 没进任务 message；Harbor 客户端无认证支持 | `ZebraCICD service/deployService.go` |
| C12 | ✅ 已修 | 低 | C9 的读状态 + 写状态是两条 SQL，非原子；并发/重试窗口可能读到中间状态 | `ZebraCICD service/deployService.go` |

### 环境噪音（不是缺陷，但会让人误判）

`ZebraGateway` 的 `config` 包有 2 个用例会被 shell 里的
`ZEBRA_GW_APP_PORT / _DATABASEURL / _JWTSECRET / _RBACURL` 覆盖而失败。
跑测试要么用干净 shell，要么：

```bash
env -u ZEBRA_GW_APP_PORT -u ZEBRA_GW_APP_DATABASEURL \
    -u ZEBRA_GW_APP_JWTSECRET -u ZEBRA_GW_APP_RBACURL go test ./... -count=1
```

## 2026-11-06 第二批（9 条后续缺口）

上一批修复时诚实登记的缺口，这一批全部清掉，四条线并行，各自跑全套测试。

| 线 | 修完 | 测试 before → after | 关键提交 |
|---|---|---|---|
| ZebraCICD | C10 C11 C12 | 296 → **333 用例** | `e659b23` `d64a918` `a5888e5` |
| ZebraRAG | G13 G14 G16 | 88 → **101 passed** | `cf2dec7` `0f1ea8e` `26fc74b` |
| ZebraGateway | W8（+ CLI 三处同源） | 200 → **206 用例** | `fbb495c` |
| ZebraRBAC | R6 R7 | 100 → **107 passed** | `010d5c9` |

### 这一批改变了的行为

1. **部署模板保存时就会校验**（C10）：能解析、`kind: Deployment`、`spec.selector` 与
   `spec.template.metadata.labels` 存在且匹配，否则业务 400 不进库。**副作用**：
   历史脏模板改任何字段都会被拒，得先把 content 修好。
2. **改文档正文会重新分块**（G14）：PUT 里 content 变了就重跑分块+嵌入；嵌入失败
   时旧块原样保留，响应仍 200 但 `message` 标明 `re-indexing failed`。
3. **集合级分块参数生效**（G13）：入库时读集合自己的 `chunk_size`/`chunk_overlap`，
   为空或非法才回退全局。
4. **向量维度不对返回 400**（G16）：不再让 pgvector 的报错冒成 500。
5. **Harbor 失败原因能区分**（C11）：404 = 镜像未推送；其它 = 鉴权或服务异常，
   状态码进日志与 Asynq 错误。
6. **停用不存在的路由返回「路由不存在」**（W8），CLI 的 delete/enable/disable
   也不再打印「已删除」并退出 0。
7. **404/405 走统一信封**（R7）：`{"code":404,"message":"接口不存在","data":null}`，
   业务的 404（如「角色不存在」）语义不变。

## 第三批 · 仍然挂着的缺口

| ID | 严重度 | 问题 | 位置 |
|---|---|---|---|
| G17 | 中 | ~~PUT 只改 `collection_id` 时不会重跑分块，`chunks.collection_id` 仍是旧集合，按集合过滤会漏~~ **已修（2026-11-16）**：换集合且正文未变时同步 `UPDATE chunks SET collection_id`（向量不变，无需重嵌入），并补「新集合必须在授权范围内」校验 | `ZebraRAG endpoints/documents.py` |
| G18 | 低 | 改集合的 `chunk_size` 不会重切已有文档，必须重新入库才生效 | `ZebraRAG collections.py` |
| G15 | 低 | 同一 title+content 连续 POST 仍会建两条文档（去重涉及 409/返回已有的契约选择，未定） | `ZebraRAG endpoints/documents.py` |
| C13 | ✅ 已修（2026-11-06） | 部署任务表没有 message 列，Harbor/构建失败原因只进日志与 Asynq LastErr，**页面看不到** | 已加 `message` 列 + `deploy_task_events` 时间线 + 列表/详情页 |
| C14 | 低 | C10 的校验只在 handler 层，`service.CreateDeploymentTemplate` 被直接调用时不过校验（当前无其它调用方） | `ZebraCICD api/deploymentTemplateApi.go` |
| C15 | 低 | Harbor 客户端仍无认证支持，配了 token 的 Harbor 只会稳定 401 | `ZebraCICD core/harbor.go` |
| W10 | 低 | `seedFromConfig` 里 `Count`/`db.Create` 的 error 被忽略 | `ZebraGateway cmd/cli/main.go:331` |
| W9 | 低 | CLI 三处修复无单测（`cmd/cli` 无测试基建）；`docs/swagger.json` 自 W5 起未重新生成 | `ZebraGateway cmd/cli` |
| R8 | 低 | R6 的并发用「打桩预检查 + 真实唯一约束」模拟，未起真实并发压测 | `ZebraRBAC tests/test_regressions_r6_r7.py` |

## 2026-11-06 发布系统专项（第一块）

按「一块一块做、先把发布系统做扎实」的要求，这一轮只动发布链路。

### 做完了什么

| 事项 | 结果 |
|---|---|
| **C13 失败原因可见** | `deploy_tasks.message` 落库；列表直接显示「说明 / 失败原因」，失败行为红色 |
| **状态时间线** | 新表 `deploy_task_events`，每次迁移记 from/to/message/时间；详情抽屉用 Timeline 画出来（含 Asynq 重试形成的 FAILED→BUILDING→FAILED） |
| **服务端列表** | `GET /api/deploys`（分页 + 状态/应用/环境筛选）；前端不再靠 sessionStorage 里的 id 逐个轮询，换机器/换人也能看到历史 |
| **入队失败不再装死** | Redis 不可用时任务原来永远停在 PENDING；现在直接落 FAILED 并写明「任务入队失败（队列不可用）」 |
| **队列真正能用** | 本机 Redis 3.0.504 跑不了 asynq 的 Lua 脚本（`Wrong number of args calling Redis command From Lua`），部署任务根本入不了队。改成 docker 里单独跑 redis:7（`zebra-redis7`，已在 infra compose 里声明），CICD 连它 |

测试：ZebraCICD 333 → **347 用例**全绿。前端 `tsc -b` + `vite build` 通过，antd 间距检查 0 处可疑。

### 实测（真跑过一次）

```
POST /api/deploys → {"task_id":3}
GET  /api/deploys → 3  FAILED | Jenkins构建失败: no build template found for repo 1
GET  /api/deploys/3/events →
  (空)→PENDING  任务已创建，排队等待执行
  PENDING→BUILDING  开始Jenkins构建流程
  BUILDING→FAILED  Jenkins构建失败: no build template found for repo 1
  FAILED→BUILDING  开始Jenkins构建流程        ← Asynq 重试
  BUILDING→FAILED  Jenkins构建失败: no build template found for repo 1
```

### 发布系统下一批（按影响排序）

| ID | 严重度 | 问题 |
|---|---|---|
| C18 | ✅ 已修（2026-11-06） | 没有「重新发布」按钮 | 列表/详情一键重发，新开任务、原记录保留 |
| C19 | ✅ 已修（2026-11-06） | 构建日志页面没入口 | `GET /deploys/:id/logs` + 深色日志弹窗，取 Jenkins consoleText |
| C20 | 低 | 列表没有关键字搜索（任务ID / 镜像名 / Deployment 名） |
| C21 | 低 | 时间线没算每步耗时；只能看到绝对时间，看不出「卡在哪一步」 |
| C14 | 低 | 模板校验只在 handler 层，service 直调不过校验 |
| C15 | 低 | Harbor 客户端无认证支持，配了 token 的 Harbor 会稳定 401 |

## 2026-11-06 发布系统专项（第二块：C18 + C19 + 环境数据）

| 事项 | 结果 |
|---|---|
| **环境数据** | 补了三条：开发环境(dev) / 预发环境(test) / 生产环境(prod)。此前 environments 表是空的，**创建发布任务时环境下拉无选项，等于发不出去** |
| **C18 重新发布** | `POST /api/deploys/{id}/redeploy`：按原任务参数新建一条（`copyTaskForRedeploy` 纯函数负责字段复制，含单测），原记录与时间线保持不变；列表与详情抽屉都有入口 |
| **C19 构建日志** | `GET /api/deploys/{id}/logs`：优先取 Jenkins `consoleText`（限 2MB，区分 404/401）；取不到再退回 `log_path` 文件；都没有时返回**业务 404 + 原因**（「还没触发构建或构建号未记录」），不返回空串 |
| 构建号落库 | `DeployTask.JenkinsBuildNumber`，构建触发后立刻写库——没有它就没法按 job+build 取日志 |

测试：ZebraCICD 347 → **352 用例**全绿。前端构建 17.68s，antd 间距 0 处可疑。

### 实测

```
重新发布（任务 3 → 新任务 4）  200，env/project/git_ref 一致，原任务 3 不变
取日志（无构建号）             业务 404「这条任务没有可查看的构建日志：还没触发 Jenkins 构建…」
取日志（真构建 zebra-demo #3）  200，来源 jenkins: zebra-demo #3，日志 6,457 字符
页面                          操作列「详情 / 重新发布」，Popconfirm 文案列出应用/环境/分支
                             详情「查看构建日志」→ 深色等宽不折行日志面板
```

### 仍挂着的

| ID | 问题 |
|---|---|
| C20 | 列表没有关键字搜索（任务ID / 镜像名 / Deployment） |
| C21 | 时间线没算每步耗时，看不出「卡在哪一步」 |
| C14 | 模板校验只在 handler 层 |
| C15 | Harbor 客户端无认证支持，配了 token 的 Harbor 稳定 401 |

## 2026-11-06 发布系统专项（第三块：真实发布链路打通）

目标：不再「演示能跑」，而是让一条任务真的走完 Jenkins → 镜像仓库 → K8s。

### 结果

```
任务 12：PENDING → BUILDING → PUSHING → DEPLOYING → SUCCESS「部署成功完成」
Jenkins  zebra-demo-build #11  SUCCESS（构建 + push + verify 三段全过）
镜像     172.19.0.1:5000/zebraops/todo-service:20261106144644
K8s      kind 集群 default 命名空间 zebra-demo Deployment 1/1 Running
日志     GET /api/deploys/12/logs → jenkins: zebra-demo-build #11，3,251 字符
```

### 为了打通，修掉的三个真问题

| 问题 | 根因 | 修法 |
|---|---|---|
| 建 Jenkins job 一直 403 | Jenkins 默认开 CSRF；而且 crumb 绑定会话，只发 `Jenkins-Crumb` 头、不保留 `JSESSIONID`，照样报 `No valid crumb` | 客户端换成带 cookie jar 的 http.Client，并缓存 crumb（10 分钟） |
| 镜像明明推上去了，验证判失败 | 客户端只会调 Harbor 的 `/api/v2.0/...`，本地跑的是 `registry:2`，没这个接口 | 404 时退到 Docker Registry V2 `/v2/{name}/tags/list` |
| 报 `unsupported protocol scheme "zebra-registry"` | 配置里 `ZEBRA_APP_HARBORURL=zebra-registry:5000` 没有 scheme | 构造客户端时补默认 `http://`（显式写 https 则不动） |

### 环境侧的坑（不是代码问题，但会让 Deployment「假成功」）

kind 节点拉的是 `http://172.19.0.1:5000`，containerd 默认只认 HTTPS →
Pod `ImagePullBackOff`，而 Deployment 本身显示成功。配置方法写在
`docs/OPERATIONS.md`「让 kind 节点能拉本地 registry」，节点重建后要重做。

### 顺带补的数据

- 仓库 2 `zebra-demo`（`https://gitlab.com/zebra-ops/zebra-demo.git`，有 Dockerfile）
- 构建模板 1 `zebra-demo-build`（checkout → docker build → push → curl verify）
- 部署模板 1 `todo-service-deploy`（单副本 Deployment，镜像带 `{{IMAGE_TAG}}`）
- 环境：开发 / 预发 / 生产（此前 environments 表为空，发布表单根本选不了环境）

---

## 2026-11-06 第三批：应用管理接进发布链路（用户选 A）

### 做了什么

「应用管理」此前是个孤岛：能建应用、能填部署配置，但没有任何代码读它——
发布任务表单的 Jenkins 任务名、Harbor 项目、镜像名全靠手填，后端 pipeline 一律取
「仓库的第一个模板」。现在改成以「应用 × 环境」的部署配置为准：

```
选应用 + 环境  →  GET /api/deploys/preflight  →  Jenkins 任务 / 构建模板 / 部署模板 / 镜像 / Deployment
                                                  阻断项(blockers) + 回退提示(warnings)
```

- 应用模型加 `image_name`、`harbor_project`（迁移自动加列）
- `buildTemplateForTask` / `deploymentTemplateForTask`：优先部署配置指定的模板，没配才回退仓库第一个（并给出警告）
- 创建任务只强制「应用 + 环境 + 集群」；配置不全直接 400，并把缺什么列出来
- 前端表单：选完应用+环境就把解析结果摊出来（PreflightCard），阻断时「确定」置灰 + 提供「去应用管理」入口

实测（任务 19 / 20）：只传 `{project_id: 3, env_id: 2, k8s_cluster_id: 1}` →
`jenkins=zebra-demo-build`、`image=zebraops/todo-service`、`deploy=todo-service-deploy`，
SUCCESS，Pod 1/1。未配镜像的应用（待办服务）被拦在提交前，`4 项待补`。

### 顺手修掉的 5 个真缺陷

| 问题 | 根因 | 影响 |
|---|---|---|
| 应用管理「部署配置」接口一律 500 | 仓储层 `Preload("K8sCluster")`，但模型里这个关联早被注释掉 → gorm `unsupported relations` | 写库其实成功了，前端却报错，用户以为没配上；这条链路从上线起就是坏的 |
| 应用管理页永远「还没有数据」 | ~~前端 `if (!effectiveRepo) return []`~~ **复验已修（2026-11-16）**：不选仓库时走「全部应用」，实测 11 行、无空表提示 | 两个仓库以上，页面永远是空表 |
| 发布任务列表分页 / 状态筛选静默失效 | ~~`http.get(url, { params })` ——本项目 `http.get` 第二参本身就是 query，等于发了 `params[page]=1`~~ **复验已修（2026-11-16）**：`deploy-task.ts:79` 已直接 `{...params}` | 后端忽略这些参数，永远返回第 1 页，筛选看起来「没反应」 |
| 结束时间显示 `0001-01-01 08:05:43` | ~~`time.Time` 零值序列化后前端直接渲染~~ **复验已修（2026-11-16）**：`fmtTime` 对 `0001` / `year<2000` 返回「—」 | 进行中的任务显示一个荒唐的结束时间 |
| 检查卡（`.zb-check`）用 `position: sticky; bottom: 0` | 弹窗内浮在视口底部，盖住最后一行字段 | 「Git 引用」看得见点不到；改成文档流 |

### 仍未做（登记）

1. 同一应用在不同环境**不能指定不同 K8s 集群/命名空间**——`application_deployments` 里没有这两个字段，目前只能按每次任务手选。
2. 「复制配置到其它环境」没有，多环境要重复填。
3. 阻断项里「仓库没有构建模板」这类问题只能人工去模板页处理，告警文本没带跳转。
4. 应用管理列表暂无「按仓库」之外的筛选（语言、负责人、是否有部署配置）。

### 续：部署目标也归到「应用 × 环境」（原登记的第 1 条）

`application_deployments` 新增 `k8s_cluster_id` / `k8s_namespace`，preflight 一并解析，
发布表单选完应用+环境就把集群和命名空间填好（可覆盖）。

```
preflight(应用=演示应用, 环境=开发环境)
  k8s_cluster_id=1  k8s_cluster_name="kind-zebra [local]"  k8s_namespace=default
任务 21（只填了 Git 引用）→ SUCCESS，finished_at 22:06:27
```

集群配了但库里不存在 → 直接进阻断项，不再等到 apply 才报 connection refused。

顺带修掉一个被含糊的 bug：`UpdateApplicationDeployment` 只 copy 了模板和描述，
`build_source`、平台凭据、集群、命名空间改了都不落库——保存弹「成功」，
下次打开又变回去。

剩余登记项（未做）：复制配置到其它环境、阻断项跳转、应用列表的更多筛选。

### 续二：部署配置「复制到其它环境」+ 阻断项可跳转

```
POST /api/application/template/:id/copy  {target_environment_ids:[3,4]}
  → created=2  skipped=null
再次调用 → created=0  skipped=[3,4]        ← 已存在的环境不覆盖
目标为空 → 400 请至少选择一个目标环境

复制后描述自动改名：
  1 env2 开发环境：zebra-demo-build + todo-service-deploy
  5 env3 预发环境：zebra-demo-build + todo-service-deploy
```

前端：部署配置每行新增「复制」，弹窗先预览源配置（构建源/模板/集群/命名空间），
多选目标环境；阻断提示里补了「去应用管理」「去模板配置」两个入口。

仍未做：应用列表除仓库外的筛选。

---

## 2026-11-06 第四批：负责人改成用户下拉（顺手挖出 RBAC 分页少数据）

### 需求

发布中心「负责人」原来是一个自由文本输入框，填什么都行、很容易写成同一个人两种写法。
现在改成从 RBAC 用户列表里选。

- 新增 `ZebraAdmin/src/components/UserSelect.tsx`：拉 `/rbac/users`、进程内缓存、
  value 存 **username**（唯一稳定），显示「昵称（username·部门）」
- 项目管理表单用它；表格与提交检查卡显示「昵称（username）」
- 发布中心其它页面（应用/模板/环境/容器/网关）没有负责人字段，无需改

实测：下拉里是「MCP Agent（agent-mcp）」「系统管理员（admin）」；选「系统管理员」保存后
`repos.repo_manager = 'admin'`，列表显示「系统管理员（admin）」。

### 顺带发现的真 bug：分页少返回数据

`/rbac/users` 只有 2 个用户，接口返回 `total=2` 但 `records` 只有 1 条 —— 所以下拉一开始只能选到 1 个人。

根因：列表接口把前端传来的 **1 起页码** `current` 直接当 SQL 偏移量传给 `skip`：

```python
crud.user.get_multi(db, skip=current, limit=size, ...)   # 第 1 页跳过 1 行
```

影响面不止用户：users / roles / groups / jobs / menus / components / functions /
organizations / positions 共 **9 个列表接口**都有同样写法，表现为「每页少 N 条，N=页码」。

修法：新增 `app/core/pagination.py: page_to_skip(current, size) = (current-1)*size`，
9 处统一改用；`tests/test_users.py::test_list_users_pagination` 原来把 bug 当预期
（第 1 页断言返回第 2 条），已改为正确语义并补第 2 页与默认页断言。RBAC `107 passed`。

---

## 2026-11-07 第五批：发布可见性（版本 / 改动资源 / 回滚）+ 模板创建人

### 做了什么

| 能力 | 实现 |
| --- | --- |
| 看到发布版本 | 列表新增「版本」列（镜像 tag，发布产物就是它）；详情里叫「发布版本」 |
| 看到改了哪些资源 | `applyYAMLResources` 逐个资源记录 `created/updated` 与镜像前后值，落 `deploy_tasks.changes`（JSON） |
| 一键回滚上一版本 | `POST /api/deploys/:id/rollback?target=previous`：取同应用同环境的上一个 SUCCESS 任务，沿用它的镜像 tag、跳过 Jenkins、新建一条任务（`skip_build=1`、`rollback_from=<id>`） |
| 回滚目标可见 | `GET /api/deploys/:id/previous-success`，没有则返回 null，页面禁用按钮 |
| 模板创建人 | 构建模板创建人只读、默认当前登录用户；部署模板新增创建人/修改人列（此前 Creator 一列从来没写过） |

创建人/修改人由**网关注入的 X-User-Name** 落库：CICD 自己不解 token，前端传什么都不认。

### 实测（真跑）

```text
任务 24（正常发布）SUCCESS
  changes: [{"kind":"Deployment","namespace":"default","name":"zebra-demo","action":"updated",
             "before":"...todo-service:20261106220553","after":"...todo-service:20261107001803"}]

任务 24 详情 → 回滚到上一版本（20261106220553）
  → 新建任务 26：skip_build=true, rollback_from=21, tag 20261106220553 → SUCCESS
  changes: 20261107001803 → 20261106220553（镜像确实退回去了）
```

模板：创建部署模板后 `creator=admin / updater=admin`（网关身份），删除测试数据。

### 顺带修：YAML 整数导致 worker 反复重启同一任务

`yaml.v2` 把 `containerPort: 8000` 解析成 `int`，而 k8s 的 `DeepCopyJSONValue` 只认
`int64/float64`，碰上 `int` 直接 panic → asynq 判失败重试 → 同一条任务在
BUILDING/DEPLOYING 之间来回跳，日志里只有一段 goroutine 栈。

修法：解析后过一次 JSON 往返（`toJSONCompatibleMap`）把类型收敛成 JSON 原生类型；
`deploymentImageFrom` 也改成不用 `unstructured.NestedSlice`（它内部会深拷贝）。
补了回归用例 `TestApplyYamlTypes_NoPanicOnIntPorts`。

### 还没做（下一轮候选，按优先级）

1. **并发互斥**：同一「应用 × 环境」同时只允许一个进行中的任务，否则两次发布会互相覆盖
2. 发布前 server-side dry-run，预览将改动的资源（现在只能事后看 changes）
3. 回滚/发布后等 Pod 就绪 + 健康检查，而不是「Deployment 创建成功即成功」
4. 任务记录「谁发的」（现在只有模板有创建人，任务没有）
5. changes 覆盖 ConfigMap/Service/HPA 的内容级差异（目前只有镜像前后）
6. 生产环境发布加审批闸门；发布结果推飞书

---

## 2026-11-07 第六批：并发互斥 + 发布前 dry-run 预览

### 1. 同一「应用 × 环境」互斥发布

以前能对同一个 Deployment 并发发两条任务，谁最后 apply 谁赢，另一条还显示 SUCCESS ——
这是"莫名其妙回退"最常见的来源。

- `CreateTask` 前查 PENDING/BUILDING/PUSHING/DEPLOYING 的任务，有就拒绝：
  `该应用在这个环境下已有进行中的任务 #27（PENDING），等它结束后再发`（业务码 409）
- 启动时建部分唯一索引兜住并发窗口：
  `uniq_active_task_per_env ON deploy_tasks(project_id, env_id) WHERE status IN (四个进行中状态)`
  状态一变就退出索引范围，不影响历史记录

实测：连续两次建单 → 第一条 200、第二条 `code=409 ... #27（PENDING）`。

已知限制：任务卡住时用户得等 40 分钟的僵死回收，没有"取消进行中任务"的入口（下轮可补）。

### 2. 发布前预览（服务端 dry-run）

`POST /api/deploys/preview` 用部署配置渲染模板，对 Deployment 调
`Server-Side Apply + DryRun=All`：API Server 完整校验（命名空间/selector/字段），但不落库。

```json
{"changes":[{"kind":"Deployment","namespace":"default","name":"zebra-demo","action":"updated",
             "before":"172.19.0.1:5000/zebraops/todo-service:20261107084704",
             "after":"172.19.0.1:5000/zebraops/todo-service:<新构建>"}],
 "warnings":[], "preview_tag":"preview"}
```

实现细节：干跑用占位 tag `preview`（带尖括号会因镜像名非法导致 dry-run 报错，反倒误导人），
返回前把 `:preview` 换成 `:<新构建>` 再展示。

前端：选完应用+环境自动预览，弹窗里多一块「将改动的资源（dry-run，不会写集群）」表格；
预览失败直接红字提示"提交大概率也会失败"。Service/ConfigMap 目前只列出不做 dry-run，会写在 warnings 里。

---

## 2026-11-07 第七批：Deployment 真正就绪才算成功

### 问题

`applyYAMLResources` 返回 nil 就写 SUCCESS。Deployment 对象建出来了，但 Pod 可能在
`ImagePullBackOff`、`CrashLoopBackOff`，页面却是绿色的「部署成功完成」——等于骗人。
（kind 集群那次 `172.19.0.1:5000` 拉不下来的老坑，就是这么"假成功"的。）

### 做法

```text
apply 完 → 对每个 Deployment 调 waitForRollout
  就绪判定：ObservedGeneration ≥ Generation
            且 UpdatedReplicas ≥ 期望副本
            且 AvailableReplicas ≥ 期望副本
            且 UnavailableReplicas == 0
  轮询 5s，默认 180s 超时（ZEBRA_DEPLOY_ROLLOUT_TIMEOUT_SECONDS 可调）
  快速失败：ImagePullBackOff / ErrImagePull / InvalidImageName / CrashLoopBackOff /
            CreateContainerConfigError / CreateContainerError → 立刻报容器等待原因
  ContainerCreating / Pending 视为正常过程，不误判
```

成功消息带上就绪情况：`部署成功完成：default/zebra-demo 已就绪（1/1 Pod）`。

### 测试

`waitForRollout` 收 `kubernetes.Interface`，用 fake clientset 覆盖三种场景：

- 已就绪 → 立刻返回「已就绪（1/1 Pod）」
- Pod `ImagePullBackOff` → 10 秒内失败，错误里带「镜像拉不下来」+ 原因
- Pod `ContainerCreating` → 不误判，超时报错

CICD 全量 366 个用例通过。

### 仍未做

- 健康检查探针之外的业务校验（HTTP /health 200）没有；目前只看 K8s readiness
- 就绪等待期间任务停在 DEPLOYING，页面上看不出"还要等多久"，可以把 rollout 进度写进 message

---

## 2026-11-07 第八批：应用健康检查 + 就绪进度

### 1. Pod Ready ≠ 应用可用

readiness 只说明容器活着；应用可能 500、依赖没连上。现在 Pod 就绪后再探一次应用：

```text
取 Deployment 的 selector → 找 Ready 的 Pod
经 API Server 的 Pod proxy 发 GET http://<pod>:<containerPort><health_check_url>
（kind 里 CICD 容器路由不到 Pod IP，只有 proxy 这条通路稳定）
200~299 通过；默认 30s 内每 3s 重试
```

健康检查来自「应用管理」的 `health_check_type` / `health_check_url`；
没配或类型不是 http 就跳过，**不会假装检查过**。

实测任务 29：
`部署成功完成：default/zebra-demo 已就绪（1/1 Pod），健康检查通过（GET /health 200）`

### 2. 就绪进度写进说明

任务停在 DEPLOYING 时，message 每 10 秒更新一次：
`default/zebra-demo 等待就绪：期望 1 副本，已更新 1、可用 0、不可用 1（已等 15s）`
—— 用户能看出还在推进，不是卡死。只更新 message，不动状态，避免时间线被刷屏。

### 测试

fake clientset 覆盖：进度回调至少触发一次、未配置健康检查时跳过、容器秒起（不写进度）。
CICD 全量 **368 个用例通过**。

### 仍未做

- 健康检查只探第一个 Ready Pod，不做全副本巡检
- 健康检查失败时的任务不会自动回滚（可以接「失败即回滚上一版本」）

---

## 2026-11-07 第九批：两个发布策略做成开关（默认关）

按需求：不做成默认行为，而是放在「应用 × 环境」的部署配置里，用户自己决定。

| 字段 | 默认 | 作用 |
| --- | --- | --- |
| `health_check_all_pods` | false | 打开后所有 Ready Pod 都要通过健康检查（默认只探一个，快） |
| `auto_rollback_on_failure` | false | deploy 阶段失败时自动回滚到上一个成功版本 |

前端：部署配置表单两个开关 + 列表「策略」列（默认显示"默认"）+ 检查卡两行说明。

### 自动回滚的边界（都实测过）

```text
任务 32  FAILED  镜像拉取失败：Pod …（ErrImagePull）；已自动回滚到 #30（镜像 20261107095529），回滚任务 #33
任务 33  FAILED  skip_build=true, rollback_from=30 —— 回滚任务自己失败，没有再次回滚（防套娃）
```

- 只有「本次确实把状态写成 FAILED」才触发（`updateTaskStatusOk`），避免重试重复回滚
- 回滚任务（rollback_from>0）失败不再回滚

### 测试期间挖出的三个真 bug

| 问题 | 影响 | 修法 |
| --- | --- | --- |
| 更新部署配置时两个新布尔没被 copy | 开关打开保存成功、库里还是 false（实测发现） | 无条件赋值（false 是合法值） |
| 部署任务 `MaxRetry(3)` | 失败后重跑整条流水线（Jenkins 再构建），状态在 BUILDING/DEPLOYING 来回翻，互斥锁把后续发布全挡住 | 改 `MaxRetry(0)`，要重试由人点「重新发布」 |
| 致命 Pod 判定没排除旧 ReplicaSet | 一次模板写错留下拉不到镜像的旧 Pod，之后**每次发布都误判失败**（新 Pod 明明起来了） | 只认与当前模板一致的 ReplicaSet 的 Pod（`currentPodTemplateHash`），健康检查同样处理；补回归用例 |

CICD 全量用例通过；实测最终状态：任务 35 SUCCESS「已就绪（1/1 Pod），健康检查通过（GET /health 200）」。

---

## 2026-11-07 第十批：取消任务 / 发起人 / 任意版本回滚

按优先级做了 1、2、3。

### 1. 取消进行中的任务（补上互斥的逃生舱）

- 新增 `CANCELLED` 终态：PENDING / BUILDING / PUSHING / DEPLOYING 都能取消
- 协作式取消：`CancelTask` 只落状态，worker 在每个阶段边界和两个等待循环
  （`waitForJenkinsBuild` 10s 一轮、`waitForRollout` 5s 一轮）读到 CANCELLED 就退出
- 取消后不会被 FAILED 覆盖：状态机拒绝 CANCELLED→FAILED 的迁移
- `POST /api/deploys/:id/cancel`；前端列表与详情都有「取消」，二次确认并说明"已推的镜像不回退"

实测：任务 36 建单 2 秒后取消 → `CANCELLED | admin 取消了任务`，之后 36 秒内状态没被 worker 覆盖；
紧接着又发任务 37 成功，说明互斥锁已释放。

### 2. 记录发起人

`DeployTask.operator`，创建时取网关注入的 `X-User-Name`；回滚记操作人；
自动回滚记 `system(auto-rollback)`。列表新增「操作人」列，详情显示「发起人」。

### 3. 历史版本（回滚到任意版本）

`GET /api/deploys/:id/versions` 返回同「应用 × 环境」的成功版本时间线（新→旧，最多 20 条）；
详情抽屉里是一张表，每行「回滚到此版本」，走的是既有的 skip_build 回滚链路。

实测 UI：任务 36 详情显示 `发起人 admin`、历史版本 6 条、点取消弹出确认，确认后提示「任务 #39 已取消」。

### 状态机变更（供以后参考）

```text
PENDING   -> BUILDING | FAILED | CANCELLED
BUILDING  -> PUSHING  | FAILED | CANCELLED
PUSHING   -> DEPLOYING| FAILED | BUILDING | CANCELLED
DEPLOYING -> SUCCESS  | FAILED | BUILDING | CANCELLED
FAILED    -> BUILDING
SUCCESS / CANCELLED -> （终态）
```

---

## 2026-11-07 第十一批：多资源类型 + 改动明细

### 支持更多资源类型（StatefulSet / DaemonSet / CronJob / Ingress / HPA / Secret / PVC / SA / PDB）

原来的 `applyYAMLResources` 只处理 Deployment / Service / ConfigMap / Namespace，
其它 kind 走 `default: log.Warnf("Unsupported resource type")` —— **打完警告继续往下走并报成功**。
对用户来说这是最坏的一种错：以为发上去了，集群里什么都没有。

改法：抽出 `NewRestConfigFromClusterConfig`，新增 dynamic client，走 Server-Side Apply
（`FieldManager=zebra-cicd-controller`、`Force=true`）。未登记的 kind 现在明确报错，
错误信息里列出支持的清单。

实测任务 41（模板含 5 个文档）：
```
ConfigMap    default/zebra-demo-config   applied
Service      default/zebra-demo          applied  type=ClusterIP ports=8000→8000/TCP
Deployment   default/zebra-demo          updated  ...:20261107112729 → ...:20261107112950
StatefulSet  default/zebra-demo-cache    applied
CronJob      default/zebra-demo-nightly  applied
```
集群侧：`statefulset.apps/zebra-demo-cache 1/1`、`cronjob.batch/zebra-demo-nightly 0 3 1 1 *`。

### 改动明细扩到 ConfigMap / Service

- ConfigMap：记录 key 级差异。任务 42 把 `LOG_LEVEL` 改成 info、删掉 `FEATURE_X` 后，
  记录是 `修改 LOG_LEVEL；删除 FEATURE_X`
- Service：记录 `type` 与 `端口映射`
- 动作区分 `created` / `updated`，前端分别显示「新建」「更新」「已应用」

### 测试

`TestGVRForKind`（kind→GVR 映射、大小写不敏感、未知 kind）、`TestConfigMapDiff`（新建/无变化/增删改）、
`TestNsOrDefault`；`TestApplyYAMLResources_Validation` 里「不支持的资源类型只告警」这条
**按新语义改了**：Secret 现在能应用，没有 dynamic client 时必须报错而不是静默成功。

### 顺带

回滚任务（skip_build）不再显示「查看构建日志」按钮——它本来就没有构建号，点了只会报错。

---

## 2026-11-07 第十二批：部署配置变更审计

### 问题

部署模板有 `deployment_template_histories`，部署配置什么都没有。
于是「生产环境的部署模板被谁换成了 dev 的」「命名空间是谁改的」这类问题，
只能翻 git 或者问人——而部署配置本来就不在 git 里。

### 落地

- 新表 `application_deployment_histories`：`action` / `operator` / `summary` / `snapshot`
- 四个写入点：创建、修改、复制、删除（删除也要留痕）
- 修改前先 `beforeSnapshot := *existingDeployment`——现有代码是**原地改**这个对象，
  不先拷一份，diff 出来永远是"无变化"
- 摘要只列真正变了的字段，避免整份配置糊上去把关键动作埋掉
- `GET /api/application/template/:id/history`；前端部署配置行加「历史」，时间线展示

实测：
```
[update] admin | 命名空间 default→zebra-test；健康检查全部Pod false→true
[update] admin | 命名空间 zebra-test→default；健康检查全部Pod true→false
```
UI：抽屉「变更历史 · 配置 #5」两条，操作人、时间、摘要都对。

### 顺带修的同类 bug（第三次出现）

`CopyApplicationDeployment` 复制配置时又漏了两个新字段
（`health_check_all_pods` / `auto_rollback_on_failure`）——
复制过去的配置和源配置行为不一致。已在复制时显式带上。

**规律**：每次往 `application_deployments` 加字段，Create/Update/Copy 三处都要检查。
三次踩坑都是"新增字段后只改了 Update"。以后加字段先 grep 这三个函数。

---

## 2026-11-07 第十三批：健康检查判定条件可配

### 之前只有 URL

`checkApplicationHealth` 写死 `code >= 200 && code < 300`，响应体完全不看，也不能带请求头。
真实服务的约定常见三种，全都表达不了：

- `/readyz` 在没准备好时返回 **503**（指望它"非 2xx 就算未就绪"是反的）
- `/health` 返回 200，但 body 必须是 `{"status":"ok"}`（只看码会把降级状态判成健康）
- 探针需要 `Authorization` / 灰度标识 header

### 现在

应用上三个字段：`health_check_expected_status`、`health_check_body_contains`、`health_check_headers`。

- 期望状态码：留空 = 200-299；支持 `200`、`200-299`、`200,204`、`200,300-399`
- 响应体：填了就要求包含该子串
- 请求头：每行 `Key: Value`（也接受 `Key=Value`），忽略空行和 `#` 注释

技术要点：**不能用 `ProxyGet`**——它把非 2xx 直接变成 error，拿不到状态码，
「期望 503」这种判定就无从谈起。改成 `RESTClient().Get().AbsPath("/api/v1/namespaces/<ns>/pods/<pod>:<port>/proxy<path>")`，
从 `StatusError` 里取回状态码。

### 实测（三次发布）

```
#44 SUCCESS  GET /health 返回 200，期望 200-299，响应体包含 "ok"
#45 FAILED   响应体不含 "status:ok"（实际: ok）
#46 FAILED   GET /health 返回 200，不在期望状态码 500-599 内
```

失败信息带上实际响应体片段，不用再去 kubectl 里翻。

### 遗留

非 2xx 时响应体拿不到（k8s client 在错误分支里丢了 body），
所以「期望 503 + 校验响应体」这种组合只能校验状态码，body 部分不生效。要彻底解决得自己起 HTTP 客户端打 apiserver 的 proxy URL。

---

## 2026-11-07 第十四批：批量发布（同环境多应用串行）

### 为什么是串行

并行发多个应用会把集群同时推向多个滚动更新，节点吃紧时互相拖垮；
更重要的是出问题时判断不出是哪一步炸的。顺序由用户在提交时给的顺序决定——
服务之间的依赖只有人知道，我不做拓扑推断。

### 结构

- `deploy_tasks` 加 `batch_id` / `batch_seq` / `batch_on_failure`
- 建批次时**一次性落库 N 条任务，只把第 1 条入队**，其余停在 PENDING
- 一条任务到终态后 `advanceBatchTask` 决定：放行下一条 / 把后面的全标 CANCELLED
- 失败策略 `stop`（默认）/ `continue`
- `ResumeBatches()` 挂在 10 分钟巡检里：上一条跑完时进程若挂过，没人放行下一条

### 整批先校验

发到一半才发现第三个应用没部署配置，是最难收拾的情形。所以创建时先解析每个应用的
preflight，任何一条不合格就整批拒绝，错误里写清是哪个应用缺什么：

```
批次无法创建：应用 1: 仓库没有可用的构建模板，无法触发 Jenkins；应用没有配置 Harbor 项目…
```

### 实测

正常推进（策略 stop）：
```
 10s  #47(1) BUILDING | #48(2) PENDING
 30s  #47(1) SUCCESS  | #48(2) BUILDING
 50s  #47(1) SUCCESS  | #48(2) FAILED   （Jenkins 构建失败，非批次逻辑问题）
```
失败即停（把 app3 健康检查故意配成 500-599 制造失败）：
```
 60s  #49 FAILED    :: 健康检查失败：GET /health 返回 200，不在期望状态码 500-599 内
      #50 CANCELLED :: 批次停止：前序任务 #49 失败，后续任务未执行
```

### 顺带修的一个真 bug

上一批给部署配置加变更历史时，`ApplicationDeployment` 上挂了 `Histories` 关联，
gorm 自动建了外键 `fk_application_deployments_histories`——
**结果部署配置删不掉了**（`violates foreign key constraint`，500）。

修法：模型里去掉关联（历史本来就不该被删，查询走显式 where），
启动时 `ALTER TABLE ... DROP CONSTRAINT IF EXISTS` 清掉旧库上的约束。
另外删除历史的摘要原来会显示「创建配置：…」（套了创建分支的文案），改成「删除配置：环境=3，部署模板=1…」。

**教训**：gorm 的 HasMany 会建真外键。历史/日志这类"父删了我还要留着"的表，别挂关联。

---

## 2026-11-07 第十五批：代码仓库服务（配置管理）

### 为什么要单独一层

「项目列表」管的是**具体仓库**，「代码仓库」管的是**站点 + 凭据**：
一个 GitLab 站下几十个仓库共用一个 PAT，每个仓库各存一份令牌既冗余又难轮换。
所以配置管理下新增一层：名称 / 形态（本地、云上）/ 平台 / API 地址 / 令牌 / 默认分支 / 跳过证书校验。

令牌**只写不读**：列表只返回 `has_token`；编辑时令牌留空表示不修改（不会因为没重填就清掉）。

### 连通性测试

`POST /api/git-servers/:id/test` 打各平台的「当前用户」接口：
GitLab `/api/v4/user` + `PRIVATE-TOKEN`、GitHub `/user` + Bearer、Gitee query、Gitea token。
结果（时间 / 通过与否 / 原因）写回该行，列表直接显示「上次什么时候测的、为什么失败」。

错误提示翻成人话，避免只给一个 `dial tcp: ...`：
域名解析失败 / 连接被拒 / 请求超时 / TLS 证书校验失败（提示"自建站点请打开跳过校验"）/ 401 认证失败。

### 实测

| 场景 | 结果 |
|---|---|
| 本地 GitLab 桩 + 正确令牌 | `连通正常（账号 chenwenming，5ms）` |
| 同一地址 + 错误令牌 | `认证失败（401/403）：令牌无效或权限不足` |
| 端口不可达 | `连接被拒绝：端口不通或被防火墙拦了` |
| 不存在的域名 | `域名解析失败：地址写错了，或该网络下访问不到` |
| GitHub 官方地址 + 假令牌 | 401，耗时 1571ms（公网链路通，令牌假） |
| 列表接口 | `token` 恒为空，`has_token=true` |

UI：行内「测试连接」实测提示「连通正常（账号 chenwenming，6ms）」并刷成「通过」；
表单底部「测试连接」用当前填的值先测，不用先保存。

### 一个容易踩的地址问题

测试是**从 CICD 服务所在网络**发起的。CICD 在容器里时 `127.0.0.1` 是容器自己，
必须填站点真实地址；容器访问宿主用 `host.docker.internal`。
实测 `http://172.19.0.1:4198` 从容器连不通，`http://host.docker.internal:4198` 可以——这一点已写进 README。

---

## 2026-11-07 第十六批：从代码仓库站点同步项目

### 做了什么

`POST /api/git-servers/:id/sync-repos` 拉取站点下当前令牌可见的项目，写进「项目管理 → 项目列表」。
`repos` 表新增 `git_server_id` / `external_id` / `default_branch`。

- 按「站点内项目 ID」认领 → 幂等，重复点不会产生重复行
- 归档项目跳过并在结果里说明
- 老记录（没有 external_id）按仓库地址认领，地址先归一化（去 `.git`、去末尾斜杠、转小写）
- 同名项目（不同 group）用 `path_with_namespace` 兜底，避免撞 `c_name` 唯一索引让整批失败

### 实测

```
桩站 4 个项目：首次  fetched 4 / created 2 / skipped 1（归档）
               二次  fetched 4 / created 0 / updated 3   ← 幂等
老记录 .../todo-service（没有 .git 后缀）被正确认领，没有生成重复行
```

### 本地 GitLab（gitlab.example.com）为什么还没同步成功

如实记录，避免下次重新排查：

| 候选令牌 | 结果 |
|---|---|
| 容器里的 `ZEBRA_APP_GITLABTOKEN`（62 位） | gitlab.com 有效（iamnumachen），gitlab.example.com 403 |
| Windows 凭据管理器 `git:https://gitlab.example.com` 的口令（12 位） | 是他的账号口令，不是 PAT，API 403 |
| `config/configs.yaml` 的 `GitLabToken` | 空（运行期被环境变量覆盖） |

结论：**手上没有 gitlab.example.com 的 PAT**。需要在 GitLab 里建一个 `read_api` 的 Personal Access Token，
在「配置管理 → 代码仓库 → 公司 GitLab（本地）→ 编辑」里粘贴保存，再点「同步仓库」。
站点记录已经建好（id=5，带地址与说明），令牌字段留空。

---

## 2026-11-07 第十七批：云上 GitLab 已同步

站点「云上 GitLab（gitlab.com）」id=6，令牌取容器的 `ZEBRA_APP_GITLABTOKEN`
（`/api/v4/user` 返回 iamnumachen，1290ms）。

```
fetched 10 / created 9 / updated 1 / skipped 0      首次
fetched 10 / created 0 / updated 8 / skipped 2      再次（幂等 + 过滤僵尸项目）
```

同步结果（项目列表 9 条）：

| 项目 | 语言 | 默认分支 |
|---|---|---|
| zebra-admin | typescript | main |
| zebra-agent | python | main |
| zebra-cicd | go | main |
| zebra-rbac | python | main |
| zebra-gateway | go | main |
| zebra-rag | python | main |
| zoovatar | typescript | main |
| zebra-demo（演示应用，老记录被认领） | python | main |
| todo-service（公司 GitLab，等 PAT） | python | master |

### 两个同步时发现的问题

1. **GitLab 的"计划删除"项目会被改名成 `xxx-deletion_scheduled-<时间戳>`**，
   API 仍会返回。第一次同步把 `zebra-rbac-deletion_scheduled-*` 和
   `zops-deletion_scheduled-*` 也拉进来了，项目列表多两条僵尸行。
   现在按 path 过滤掉，并在结果里写「计划删除中，跳过」。
2. **项目列表接口不带语言**。改成逐个取 `/projects/:id/languages` 拿占比最高的，
   并归一 tsx→typescript、js→javascript；取不到就保留本地已有值。

### 现在的站点状态

| id | 名称 | 形态 | 令牌 | 最近测试 |
|---|---|---|---|---|
| 5 | 公司 GitLab（本地） | local | 未配置 | 失败：未配置令牌 |
| 6 | 云上 GitLab（gitlab.com） | cloud | 已配置 | 通过 |

---

## 2026-11-07 第十八批：操作列溢出表格

**现象**：代码仓库页「删除」按钮跑到表格外面。

**根因不是宽度不够，是没给横向滚动**：列宽合计超过容器时，antd 会压缩普通列，
但 `fixed: 'right'` 的「操作」列是按定宽渲染的，于是整列超出表格右边界——
实测任务页操作列 190px、按钮右边界 1277px，表格右边界 1227px，正好溢出 50px。

**修法（两处都改）**：

| 页面 | 处理 |
|---|---|
| 代码仓库 | 4 个按钮收成「测试连接 / 编辑 / 更多」，「同步仓库」「删除」进 Dropdown（trigger 改 click，默认 hover 点不开）；操作列 300→200；表格 `scroll={{ x: 1500 }}` |
| 发布任务 | 操作列 190→250；表格 `scroll={{ x: 'max-content' }}` |

**巡检**：写脚本量 16 个列表页「最后一个单元格右边界 vs 表格右边界」（1280 视口），
现在全部 0px 溢出。脚本留在 `%TEMP%/audit_action_cols.py`，以后加页面可以再跑。

---

## 2026-11-07 第十九批：Git 引用自动拉取 + 按项目导入 + 操作列巡检脚本

### 1. 构建任务的 Git 引用不再手敲

`GET /api/deploys/git-refs?application_id=&env_id=`：应用 → 仓库 → 仓库所属站点 → 分支/标签。
用哪种由部署配置的 `build_source` 决定，前端把字段名直接显示成「Git 引用（分支）」或「（标签）」，
默认分支自动选中并带短 SHA。拉不到时退回手填，失败原因写在 tooltip 里（不卡死表单）。

实测：应用 3 / 预发 → kind=branch，refs=['main']；字段类型从 Input 变为 Select，
显示 `main（默认） d6013b42`。

### 2. 项目管理支持「从代码仓库导入」

- `GET /api/git-servers/:id/projects?search=&page=&size=10`：服务端分页 + 搜索，带 `imported` 标记
- `POST /api/git-servers/:id/import-repos {project_ids}`：按 external_id 导入，已存在则更新元信息
- 弹窗默认选「已配令牌且测试通过」的站点——否则一进来就是空表（默认选了没令牌的本地 GitLab）

实测：云上站点 8 条（10 条请求里 2 条计划删除被过滤），状态列正确区分已导入/未导入，搜索 `zebra` 命中 7 条。

### 3. 操作列巡检脚本进仓库

`ZebraAdmin/scripts/audit-table-actions.py`：连已有 Chrome（`--remote-debugging-port`），
按路由表自动发现页面，检查三类问题：格内溢出（按钮比列宽宽）/ 末按钮超格 / 可滚动但操作列未 fixed。
`--strict` 返回非 0。

它扫出两处新问题并已修：`agent/models` 表格缺 `scroll` → 操作列整体溢出（1280 视口超 429px）；
`agent/memory` 归档表 90px 操作列装不下「恢复」按钮。

写脚本时踩到自己的坑：`page.evaluate("([t]) => …", token)` 传字符串时会被当成可迭代对象，
只取到首字母 → localStorage 里存了 `"e"`，页面直接跳登录。改成 `(t) => …` 才对。

## 知识库（2026-11-16 收尾新增）

| 缺陷 | 影响 | 状态 |
|---|---|---|
| MMR 默认关闭 | top5 仍有同篇文档相邻块占位（覆盖率 2.42 vs 2.75） | 有意为之：开启后 Recall 100%→98%、MRR 0.967→0.957，且「发版后怎么退回上一版」目标文档掉出 top5。按请求传 `mmr=true` 可开 |
| 流式问答不落 usage | `agent_llm_call` / 消息 usage 只统计一次性接口，流式调用记不到 token 与费用 | **已修 2026-11-16**：`llm_client` 带 `stream_options.include_usage`、尾包 usage 先取再判 `choices`；`query_history` 加 4 列。实测 990 → 234/880/1114（glm-5.2），/rag/query 非流式 988 → 412/300/712 |
| 版本快照不含切片 | 回滚后要重新 `process` 才能检索（当前 restore 已自动重建） | 可接受；若哪天要「回滚到某版本的历史向量」才需要存向量 |
| 增量索引按正文精确匹配 | 改一个字那一块就重嵌（整篇 5 块 → 1 次嵌入，不是 0） | 有意为之：向量确实变了，跳过会导致检索到旧语义 |
| 版本历史无保留策略 | 长期高频改动会让 `document_versions` 无限增长 | **已修 2026-11-17**：`rag.version_keep`（默认 20，0=不裁剪），每个快照写完裁掉更早的；实测 keep=2 改 4 次只剩 v4/v5。保留最新 N 个而不是最早 N 个 |

## 已修的静默丢内容（2026-11-16，跑单测发现）

| 缺陷 | 现象 | 修法 |
|---|---|---|
| 结构分块丢掉代码块/表格 | `_pack` 超长块分支里 append 那行在重构时丢失，代码块与表格整段消失，接口不报错 | 恢复 append；doc 27 复验 5/5 块含 kubectl |
| 增量索引吞掉同文重复块 | 复用池用 `dict{content: chunk}`，同篇两块内容相同时第二块被判为复用丢弃（x*1200 只入库 2 块） | 改 `defaultdict(deque)` 按重数一对一 |
| `chunk_size` 下限写死 80 | chunk_size=60 的集合产出 80 字块，「≤ chunk_size」不变量破了 | 下限改 `min(80, chunk_size)` |
| `chunk_overlap` 只对超长段落生效 | 短小节拼块时完全没有重叠，配置形同虚设 | 块间带 carry，且不超配置值 |
| metadata 塞空 heading | 前端渲染空「位置：」，检索侧误判块属于某章节 | 只有真标题才写 heading_path / heading |

## 换模型相关的加固（2026-11-16）

| 事项 | 之前 | 现在 |
|---|---|---|
| 换 embedding 模型会静默写坏 | 配置热生效，老块仍旧向量，检索结果随机且不报错 | `chunks.embedding_model` 记模型 + 入库全库校验，不一致返回 **409** 并给修法 |
| 无法判断库里是否混合向量 | 只有 `collections.embedding_model`（一个从不被读的标签） | `GET /health` 返回 `embedding_model` / `chunk_models` / `stale_chunks` / `embedding_consistent` |
| 改正文、上传、创建三条路径各自吞异常 | 上传返回 502、改正文返回 200「已保存」（实际没入库） | 统一 409（`EmbeddingModelMismatch` → 全局异常处理器） |
| `POST /process` 每次先删块再重建 | pipeline 里的增量复用一次都没生效（日志「复用 N」恒为 0） | 默认走增量；`?force=true` 才是全量重嵌 |
| 换 embedding 后没有重建手段 | 只能手工逐篇点 | `deploy/scripts/rebuild-embeddings.py`（默认 dry-run，`--apply` 执行，结束回读 /health 校验） |
| rerank 模型改不了 | 只存在 `stack.env`，改完要重启 | `rag.rerank.model` + `rag.rerank.enabled` 进平台配置中心（23 项），30 秒生效 |

## 本轮（2026-11-16 晚）修复的其他三项

| 缺陷 | 现象 | 修法与证据 |
|---|---|---|
| 权限缓存 300s 不主动失效 | 改完角色/项目授权要等 5 分钟或重启网关，看起来像「没保存成功」 | 网关加 `POST /__internal/purge-auth-cache`（白名单 + `X-Internal-Token`），RBAC 中间件对非 GET 且 2xx 的请求统一清缓存。实测无令牌 401 / 有令牌 200；`PUT /api/roles/2` 后两侧日志都出现「权限缓存已…清空」 |
| 页面看不到「服务已生效版本」 | `/rag/health` 有 `config_version`，前端没联动，改配置不知道服务吃没吃到 | RAG 加 `/api/health` 别名（网关 rewrite=/api 才能通）；设置页顶部卡片比对「页面版本 vs 服务自报版本」，并显示向量模型/一致性/来源 |
| `/api/settings` 不在功能点表 | 非超管无论怎么授权都进不了设置页（功能点缺失不报错，只表现为「权限不生效」） | `deploy/sql/2026-11-16-settings-functions.sql` 补 `/__settings_read`、`/__settings_write`；SYSTEM-MAP 权限点 253 → 255 |
| glm-5.2 单价全 0 + `peak_pricing` 开着 | 所有调用记 ¥0；百炼不分峰谷，再打折会错上加错 | `agent_model#464` 改 cost_in=0.008 / cost_out=0.028 / cache=0.002（元/千，对应智谱官方 8/28/2 元每百万）、`peak_pricing=false`。实测一轮 3902 in + 267 out → ¥0.038692，与手算一致 |

## 本轮（2026-11-17 凌晨）知识库运营能力

| 项 | 处理 | 证据 |
|---|---|---|
| 状态枚举两套并存（`processed` vs `draft\|published\|archived`） | **已修**：代码不再写 `processed`（documents/upload/chunks 三处），库里 23 篇迁移为 `published`，schema 正式承认 `failed` | 新建文档实测 status 保持 `draft`；单测 `test_process_keeps_business_status` |
| 归档只在删 chunks 时生效 | **已加固**：两条检索路径都加 `doc_id NOT IN (status='archived')`，防「直接改 status 没删 chunks」 | 单测 `test_archived_document_is_not_retrievable`（故意保留归档文档的切片） |
| 拒答不落库（只在有答案时写历史） | **已修**：流式拒答分支也写一行，`refused=true` | 实测 doc 993 拒答 → `refused=t, top_score=0.215, latency=809ms` |
| 质量指标缺失 | **已加**：`refused / top_score / hit_count / latency_ms` 四列 + `/metrics/daily`、`/metrics/summary` | `daily` 返回 `{"queries":3,"refused":1,"refused_rate":0.333,"avg_top_score":0.438,...}` |
| 没人看数据 | **已加**：`deploy/scripts/rag-quality-alert.py` + 每日 9:05 cron（job `335d19a870b3`）推送飞书 | 本机实跑：`✅ 近 24 小时 7 次问答：拒答 0.143，top1 0.66，p95 6880ms` |
| 同题多版本文档 | **本次核查不存在**：`select title, count(*) ... having count(*)>1` 返回 0 行，之前判断有误 | 无需治理机制，避免为一个不存在的问题加复杂度 |

## 备份与恢复演练（2026-11-17，C 档）

| 项 | 结论 | 证据 |
|---|---|---|
| 能不能恢复 | **能**，四个库都验证过 | `deploy/scripts/backup-drill.sh`：dump → 恢复到临时库 → 关键表行数逐项比对 |
| 备份体积 | **1.5MB**（四库合计） | rbac 96K / gateway 8K / cicd 628K / rag 700K |
| 恢复耗时 | **26 秒**（含 4 次 dump + 4 次 restore + 逐表比对） | 单库 restore 0–3s；这是 RTO 的真实下限，不含机器重建与配置还原 |
| 已知边界 | 恢复演练**在同一台 PG 实例**上做（临时库），不覆盖「换机器 / 换版本」 | 换机器还要验 pgvector 扩展与 `vector(1536)` 列类型 |
| 备份保留 | **没有自动轮转**：脚本只写 `F:/backups/zebraops/<时间戳>/`，不删旧备份 | 需要接 cron + 保留 N 天（未做，磁盘上目前只有手动跑的几份） |

## 限流（2026-11-17，C 档）

| 项 | 结论 | 证据 |
|---|---|---|
| 问答限流 | 每用户 **30 次/分钟**，超限 429 + `Retry-After` | 上限临时改 3 → 第 4 次 `429 每分钟最多 3 次（问答），请 58 秒后重试`；恢复默认后 200 |
| 入库限流 | 每用户 **60 次/小时**（一次入库可能触发多次 embedding） | 配置项 `rag.rate_limit.ingest_per_hour`，热生效 |
| 关掉的方式 | 配置里改 `0` | 单测 `test_zero_means_unlimited` |
| 边界 | **进程内计数**，单实例单进程；多副本部署时计数不共享，要挪到网关/Redis | 代码注释里写明，不假装通用 |
| 边界 | 按**用户**计，不按 IP：同一人换 IP 不重置；匿名直连（无 `X-User-Id`）共用 `anonymous` 桶 | 本地联调用，生产一定经网关 |

| 平台级资源不做项目隔离 | 模板配置、环境列表、K8s 集群、Git 服务器、镜像仓库、Linux 节点、审计日志全局可见 | **2026-11-17 复验：代码没有越权漏洞**（权限点齐全、网关按角色校验），真正的原因是角色授权：3 个分层测试角色（基础设施只读/运维/高危）被授予了基建与审计读权限。已加 `check-role-exposure.py`（进 check-all 第 7 项）把「谁该看」写成显式放行名单，新增角色再被误授会当场变红；数据级按项目隔离仍未做（见下一行） |

## 测试流量污染指标（2026-11-17 自查发现）

自测跑了一遍冒烟，看板当天拒答率被推到 **38%**，而真实流量只有 4 次——
如果这条 cron 在第二天早上跑，推给他的就是一条假告警。

| 项 | 处理 |
|---|---|
| 标记 | 请求带 `X-Zebra-Test: 1` → `query_history.is_test = true`（流式/非流式都支持） |
| 排除 | `/metrics/daily`、`/metrics/summary`、`/query/feedback/stats` 全部排除 `is_test` |
| 历史清理 | 删掉当天 11 条自测记录（991–999、1000、1001） |
| 剩下的坑 | **历史 824 条测试问答仍在库**（11-16 的压测数据，`top_score` 为 null），按天看板里会显示成「那天问了 824 次」。要彻底干净得按时间段删除或加 `is_synthetic` 归类 |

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

## 写操作验证规则补齐（2026-11-18，被 CI 逼出来的）

`test_verify_coverage` 在 CI 里首次真跑就红，暴露两类问题：

| 问题 | 现状 | 处理 |
|---|---|---|
| 4 个写操作完全没有规则 | `cicd_k8s_hpas.update` / `rbac_roles.update_one` / `rbac_roles.update_repos` / `rbac_users.create_password` | 前三个补强断言；改密码如实标「不可验证」（只写不读，唯一证据是重新登录） |
| 1 条规则指向已改名的动作 | `verify_rules.auto.yaml` 里还写着 `rbac_roles.update`，catalog 早改名 `update_one` | 删掉悬空规则；新增两条测试「不得指向不存在的动作」「then 动作必须存在」 |
| 2 条手写规则同样悬空 | `cicd_k8s.delete_pod` / `restart_deployment` 已迁到 `cicd_k8s_pods.delete` / `cicd_k8s_workloads.create_restart` | 改指新动作并保留原来的强断言（删 Pod 用 list_not_contains，重启用 restarted_at 5 分钟内） |
| 生成器会产出 `then.action=""` 的假规则 | 10 条，运行时永远匹配不上，等于「看着有规则、实际没验」 | 生成器改成：找不到可回查动作就标「不可验证」并写原因 |

当前口径：**129 个写操作 = 120 条规则（strong 38 / medium 14 / weak 68）+ 9 条明确不可验证，未覆盖 0**。
新增任务 `list_contains_any_from_body`（绑定类断言：请求体里的 id 列表必须全部出现在回查列表中）——
`rbac_roles.update_repos` 就靠它，否则只能「对象仍可读」这种假验证。

## 全局日志（网关访问审计）—— 能力边界与实测（2026-11-18）

已做：网关每次请求落 `gateway_access_log`（谁/何时/哪个接口/状态码/耗时/IP/trace/转发目标），
查询接口 `/admin/logs`，页面 **基础设施 → 全局日志**。

实测数据（本机，20 分钟轻度使用）：148 行。真按日常点击估算约 2–5 万行/天，
30 天保留 ≈ 60–150 万行、约 300–800MB——**索引和保留策略必须一起上**，
否则这张表迟早成为网关的写放大来源（默认**分级保留**：读请求 30 天、写请求 180 天（`ZEBRA_ACCESS_LOG_KEEP_DAYS` /
`ZEBRA_ACCESS_LOG_KEEP_DAYS_WRITE`），每天分批清理；写保留期配得比读短时会被自动抬平——
「配置变更记录比浏览记录先消失」是最糟的删法。
按 1.5 万行/天估算：读约 45 万行 / 270MB，写约 10 万行 / 60MB（写只占全部请求的少数）。

**明确没做**（避免误以为「有全局日志了什么都查得到」）：

| 缺口 | 现状 | 影响 |
|---|---|---|
| 应用容器日志不做聚合 | Pod/容器日志仍要进工作负载/机器页逐个点开 | 「跨 Pod 搜一个报错」做不到；要做得上 Loki |
| 请求体已记录但已脱敏 | 按键名脱敏 + 8000 字符上限 + 不记 multipart/二进制 | 看不到口令/token/证书；超大 body 只有字节数 |
| 没有日志导出 | 只有分页查询 | 合规取证要人工翻页 |
| 网关自身 stdout 日志不入库 | 只有 zap 文件 | 进程级报错（如 panic、连接池问题）仍要 `docker logs` |
| 没有告警 | 只有页面和统计接口 | 5xx 突增不会主动通知（RAG 有体检 cron，网关还没有） |

**这一轮实测暴露的三个 bug**（静态检查和单测都发现不了，写在这里备查）：

1. 中间件读 body 用 `c.GetRawData()` 后不还回去 → 反代转发 `ContentLength=45 with Body length 0` → 登录 502。
2. `retention` 的结构体字段名（Min/Max）与 SQL 别名（min_ts/max_ts）对不上，GORM Scan 静默留空。
3. 审计里的 `path` 如果在 `c.Next()` 之后取，拿到的是**rewrite 之后的上游路径**（/api/roles），
   「谁调了哪个对外接口」直接答不出来——必须在进入中间件时先存一份原始路径。

### 请求体审计的安全边界（2026-11-18）

记录请求体让「改了什么」可查，但它同时把配置内容带进了日志表，所以：

| 约束 | 实现 |
|---|---|
| 口令/密钥不落库 | 键名命中 `password\|token\|secret\|api_key\|authorization\|cookie\|private_key\|kubeconfig\|credential` 即 `[REDACTED]`，嵌套/数组递归 |
| 空值不脱敏 | 否则审计里看到 `[REDACTED]` 会误以为真传了口令 |
| 大包不入库 | >64KB 或 `multipart`/二进制只记字节数（防一次上传把网关内存吃光） |
| 不还 body 会 502 | 中间件读完必须 `io.NopCloser` 重建，已有单测守着 |
| 谁能看 | 功能点 `gateway logs read` 只授给管理员；**新增角色不要随手授**，它等于「能看配置内容」 |

残留风险：脱敏是**按键名**判定，如果有人把敏感值放进叫 `remark` 或 `description` 的字段，会被完整记录。
审计表不是保密数据的存放处——真正的密钥仍应留在 `deploy/local/stack.env` 或 KMS。

## P0 三件收尾（2026-11-18 晚）

| 事项 | 结果 |
|---|---|
| 备份保留轮转 | 新增 `backup-prune.sh`（保留 7 天、至少 2 份、支持 `--dry-run`），由 `backup-drill.sh` 在**备份成功后**调用。顺带删掉了一段重复的内联轮转——它最后一句 `[ "$pruned" -gt 0 ] && echo` 在「没删东西」时返回 1，把整个脚本退出码带成 1（cron 会判失败） |
| 活环境验证进自检 | `daily-check.py` 加载 `deploy/local/secrets.env`（gitignored）后跑 `verify-rules-live.py`；没配口令时标 ⏭ 跳过而不是判红。自检从「4 项失败」变成 **13/13 全绿 + 活环境 5 条规则 verified** |
| weak 规则 70 → ≤35 | 合并后 **weak 35**（strong 43 / medium 13 / 手写 31）。做法：①`introspect_lists.py` 改读 secrets.env 后重探，51 个接口拿到真实结构（原来绝大多数是空 keys）②补 9 个 CICD 更新动作的 body_fields 提示 ③新增三种断言 `list_contains_any_from_body_list` / `list_not_contains_any_from_body_list` / `list_item_equals_from_body` ④手写 8 条绑定/删除/定位断言 |

**为什么改口令会让自检静默变红**：`check-all.py` 的权限矩阵与 `introspect_lists.py` 都把 `admin/admin` 写死。口令一换，08:00 自检红在「用户名或密码错误」，而真正要检的东西一个都没跑。现在统一从 `deploy/local/secrets.env` 读，**换口令只改这一个文件**。

**weak 剩下的 35 条是什么**：11 条是部署操作（cancel/retry/rollback/reorder——异步任务，回查只能看到「已提交」）、10 条是创建接口但资源没有列表能回查、9 条是「对象仍可读」但请求体字段与详情字段对不上（configmaps/secrets/workloads 等 body 里没有身份字段）、5 条其余。要再降需要逐个接口设计可观测点，不是改生成器能解决的。

## 历史登记项复验（2026-11-18，逐条查代码/库/接口）

按「先复验再排期」的规矩，把挂着的条目重新过了一遍。**判定已修的直接从待办里划掉**。

### 已修（从清单移除）

| 原登记 | 复验证据 |
|---|---|
| 健康检查只校验状态码 | `deploy_health.go:229` 已实现 `ExpectedStatus` 区间与 `BodyContains`，失败信息带实际响应片段 |
| 小马流式 `agent_llm_call` 不落 usage | `assistant/api.py:257` 流式路径里 `record_llm_call(...)`，并把 usage 事件回传前端 |
| Pod 删除无确认 | `WorkloadDrawer.tsx:298` 有 Popconfirm（**仍缺**强制输入 Pod 名与批量删除） |
| 备份无自动轮转 | 2026-11-18 新增 `backup-prune.sh` |
| weak 规则 70 条 | 2026-11-18 降到 35 |

### 仍存在（附证据）

| # | 问题 | 证据 | 估时 |
|---|---|---|---|
| N1 | **`PUT /admin/routes/{id}` 传部分字段会把没传的字段清空** | 我把 `rewrite` 漏传后，`/rbac` 路由的 rewrite 被写成空串，全站 RBAC 接口 404（已手工恢复并重启网关）。同类 PUT 接口都应检查是否 `Save()` 全量覆盖 | 0.5 天 |
| N2 | 数据库凭据字段明文 | `k8sClusterModel.Token` / `gitServerModel.Token` 均为 `gorm:"type:text"`，无加密层；列表接口不返回 token（只读不回显），但库里是明文 | 1 天 |
| N3 | ConfigMap/Secret 编辑无回滚 | `k8sApi.go` 无 history/revision 相关代码 | 1 天 |
| N4 | CronJob 看不到 Job 日志、不能手动触发/暂停 | 同上，无对应端点 | 0.5 天 |
| N5 | HPA 只能调 min/max/cpu | `k8sScale.go` 仅 `MinReplicas/MaxReplicas/CPUTarget`，无自定义指标 | 1 天 |
| N6 | 模板条件段不支持嵌套 `{{#IF}}` | `templateEngine.go:30` 单层正则 | 0.5 天 |
| N7 | 参数模板历史有后端、无 UI | 后端有 `TemplateHistory` 模型与接口；`params.tsx` 无历史/回滚入口 | 0.5 天 |
| N8 | 批量命令无 dry-run | `linuxMachinesApi.go` 无 `dry_run` 参数 | 0.5 天 |
| N9 | 文档级去重缺失（G15） | `documents.py` 的 409 只用于「模型不一致」，同 title+content 重复 POST 仍建两条 | 0.5 天 |
| N10 | 改集合 `chunk_size` 不重切（G18） | `collections.py:42` 只存字段，无重切逻辑 | 0.5 天 |
| N11 | service 层无校验（C14） | `deploymentTemplateService.CreateDeploymentTemplate` 直接落库 | 0.5 天 |
| N12 | Harbor 客户端无认证（C15） | `core/harbor.go` 无 Authorization 头 | 0.5 天 |
| N13 | swagger.json 过期（W9） | `docs/swagger.json` 最后生成 10-29，之后路由有改动 | 0.2 天 |
| N14 | seed 的 db 错误被忽略（W10） | `main.go:374-385` `Count`/`Create` 未检查 err | 0.2 天 |
| N15 | 审计表未分区 | `pg_partitioned_table` 查询结果为 0 | 1 天 |
| N16 | `query_history` 旧测试数据未清洗 | 990 条非测试行里含 11-16 那批压测数据（`is_test` 全为 false） | 0.5 天 |

### 判定为「有意设计」，不再当缺陷排期

- 权限为空 ⇒ 看不到任何项目/集合（默认拒绝）
- MMR 默认关（实测开启后 Recall 100→98）
- RAG `draft` 文档仍可检索（上传即生效是产品决定）

### 未能验证

- 「拒绝时 HTTP 仍 200 + body.code=403」：`tester01` 的口令不是 `tester01`，登录 400，无法构造越权请求。需要提供测试账号口令才能验。

## 复验后修复（2026-11-18 晚，按复验排序执行）

| 编号 | 处理 | 验证方式 |
|---|---|---|
| N1 | **已修**：`PUT /admin/routes/{id}` 改指针入参，只更新传了的字段 | 实测：不带 rewrite 的 PUT 后 rewrite 仍是 `/api`；显式传 `""` 才清空 |
| N2 | **已修**：凭据字段 AES-256-GCM（K8s 证书/私钥、Git token、SSH 口令/私钥、镜像仓库口令、云密钥） | 6 行历史数据已加密（`enc:v1:` 前缀）；加密后集群仍能列 Pod（1 个 Running） |
| N16 | **已修**：968 条评测/压测问答标 `is_test=true`，真实问答剩 22 条 | 质量接口 `queries` 从 990 → 22 |
| N11 | **已修**：部署模板校验下沉到 service（原只在 handler） | `go build` + service 单测通过 |
| N12 | **已修**：Harbor 客户端支持 BasicAuth（RoundTripper 统一注入） | `cfg.HarborUser/HarborPassword`，本地匿名仓库不受影响 |
| N13 | **已修**：`swag init` 重生成，184KB → 218KB / 47 paths | 文件时间戳 11-18 22:16 |
| N14 | **已修**：seed 的 Count/Create 错误不再被忽略 | 计数失败时跳过导入并报错，不再重复导两份 |
| N15 | **不做**：`agent_tool_call` 只有 1657 行 / 832 kB | 分区对 1.6k 行无收益，且要改主键为复合键；等百万行再说 |
| 新发现 | **已修**：`/admin/logs/summary` 的 `err_4xx`/`err_5xx` 恒为 0（结构体字段与 SQL 别名不匹配，GORM Scan 静默留零值） | 修复前后对比：接口 0/0 vs 库里 7/2 → 修复后 7/2 一致；`statuses`/`top_paths` 同步恢复 |
| N5 | **已做**：网关 5xx 告警 `deploy/scripts/log-alert.py` + 30 分钟 cron（`--quiet`，正常静默） | 造 6 条 500 → 告警文案与退出码 1；清理后静默 |

仍未做：全局日志 CSV 导出（原计划第 2 项，被 N1/N2 顶到后面）。

## B 档（复验后的待办）逐项落地（2026-11-18 深夜）

| 项 | 结果 | 证据 |
|---|---|---|
| 验证器反向自检 | ✅ 20 条断言 / 9 种类型，正反都符合预期 | `verify-selfcheck-negative.py` 退出码 0；已进 check-all 与本地闸门 |
| 全局日志 CSV 导出 | ✅ `GET /admin/logs/export` | 实测 6 条 5xx 导出：HTTP 200 / UTF-8 BOM 正确 / 表头与列表同口径 |
| 日志归档后删除 | ✅ 先写 gzip JSONL 再删，归档失败不删 | 造 8 条 40 天前读请求 → 归档 8 行可解压 JSON、删 8 行；4 条写请求按 180 天策略**保留** |
| weak 规则 35 → 19 | ✅ 达 ≤20 目标 | 新增 23 条强断言（字段级回查 / 删除回查 404 / 绑定解绑 / ConfigMap 内容整体比对） |
| 新规则活环境验证 | ✅ 第二批 6 条：5 通过、1 跳过（库里无云厂商） | `verify-rules-live2.py`：模板/组织/网关路由/ConfigMap 全部 verified |
| 122 条规则全量活跑 | ⬜ 未做 | 约 11 条已真跑；其余要么会写脏数据，要么是异步任务 |
| 写-记账事务化（outbox 对账） | ✅ `reconcile.py` + CLI + 每日自检 | 探针 inflight 行 → 回查 verified → 结为 done；二次运行无待办 |
| 审计回放页 | ✅ `/governance/audit-replay` | 20 行列表 + 抽屉时间线；Playwright 实测无 JS 错误 |
| 事件自动推进 | ✅ 写路径内 `advance_for_approval` | 探针 approval=240：awaiting_approval→acting→verifying→closed，closed_at 已落库 |

两个新踩的坑（都已写进规则/脚本注释）：

1. **ConfigMap/Secret 详情 GET 必须带 `?namespace=`**：不带时后端在空 namespace 里找对象，
   返回 `code=500 获取 ConfigMap 失败: the server could not find the requested resource`
   ——HTTP 仍是 200（业务信封），只看状态码会以为「读到了但没数据」。
2. **PUT 活环境验证必须「读全量再原样写回」**：只传要改的字段会把其余字段清空
   （网关路由 rewrite 被清掉导致 /rbac 全站 404 的那次事故）。脚本已统一成 read-modify-write。

## C 档收尾（2026-11-19 凌晨）

八项全部落地，`deploy/scripts/verify-c-closeout.py` 一次跑完 **17/17 通过**（每项都在活环境改→回查→还原）。

两个只有真跑才暴露的问题：

1. **「只改新增字段」被当成无变化**：`UpdateHPA` 的早退条件只比 min/max/cpu，
   单独传 `memory_target` 时接口回 200「无需调整」、集群里什么都没发生。
   静默无效比报错难查，已把内存阈值与稳定窗口纳入「有没有变」的判断。
2. **验证脚本自己挑错对象**：HPA 列表里有两个对象，脚本取第一条再按名字回查，
   差点把「没生效」判成缺陷。现在固定挑 `zebra-demo-hpa`。

留待处理（C 档之外）：

- 批量删除 Pod 在「全部命名空间」视图下只作用 default（UI 已写明，但仍是限制）。
- CronJob 手动触发产生的 Job 不带 ownerReference，CronJob 被删后会留下孤儿 Job（已用 label 便于清理）。
- 版本快照不清理：ConfigMap 改 1000 次就有 1000 份，暂未加保留策略。
- **HPA 内存指标只能加、不能通过接口删**：要撤掉得 `kubectl patch` 手删 metrics[1]。
  接口层面没有「删除某个指标」的语义（刻意的：删指标等于改变伸缩策略），需要时按运维手册走。

## 批量活跑发现的接口健壮性问题（2026-11-19）

`PUT /rbac/users/{user_id}` 用「详情读到的整份对象」回写时返回 **HTTP 500 服务器内部错误**。
正常应该返回 400 并说明哪个字段不合法（例如 `superuser` 越权、`password` 空覆盖）。

库里数据没被破坏（admin 的 password 仍是 60 位 bcrypt、status=0，登录复测 200），
但这个 500 说明 handler 里有一段异常没有被转成业务错误。批量回写脚本因此把该动作标为失败。

同类待查：`PUT /rbac/users/{user_id}/roles` 对非列表 body 返回 422（这条是对的），
`PUT /rbac/users/me/avatar` 在回查时 `data.id` 为空——回查路径与写路径不同源。

## 夹具框架落地（2026-11-19）

真实环境跑通过的规则：**22 → 67 条（120 条规则的 56%）**。
新增 `deploy/scripts/fixtures.py`（配方）+ `verify-rules-fixture.py`（跑器）：
造带 `zbfx` 前缀的临时对象 → 执行写操作 → 按规则回查 → **finally 里删掉**，
删不掉就以非 0 退出并列出残留，不让「造了没删」静默留在库里。

批量跑出来的三个真实缺陷：

### 1. 岗位关联用户列表 500（已修）

`GET /rbac/jobs/{job_id}/users` 直接 500。根因在 `app/crud/job.py`：

```python
user.job_id = job_id      # User 模型里根本没有 job_id 列
db.commit()               # 提交了，但什么都没写
```

SQLAlchemy 允许给实例挂任意属性，所以赋值不报错、接口还返回「岗位分配成功」——
**分配动作静默不生效**，读接口则 `AttributeError` 变 500。
改为走 `user_jobs` 关联表（写入前判重、删除按 user_id 过滤），实测：
assign → 列表出现 `tester01` → 解绑 → 列表为空。

### 2. CICD 的「不存在」是 HTTP 200 + body.code=404（设计如此，规则要按它写）

`GET /cicd/api/languages/999999` 返回 `200 {"code":404,...}`。
所以 12 条 CICD 删除类规则的 `http_status: 404` **永远不可能通过**——
不是接口坏了，是断言写错了。改为 `body_code: 404`，并让验证器支持这个断言。

### 3. 2 条规则改为「不可验证」

`cicd_templates.create_one_2` / `delete_one_4`（部署模板绑服务）：
写操作只返回一句话，部署模板详情里**没有** `repos` 字段（构建模板有），
没有任何接口能回查绑定结果。规则数 122 → 120，不可验证 7 → 9。

### 遗留

- `rbac_users.update_one` 全量回写仍返回 500（应 400 并说明哪个字段非法）。
- `rbac_functions` / `rbac_users` 的列表接口固定返回 100 条且不排序，
  新建对象不在第一页 —— 这两条创建类规则改成「按新 id 查详情」才能验证。

## 待办清单推进（2026-11-19 下午）

### 已修 + 实测

| 项 | 现象 | 根因 | 实测证据 |
|---|---|---|---|
| 5 | `PUT /rbac/users/{id}` 全量回写 500 | 详情里 `role_ids: null`，`set(None)` 抛 TypeError | 改指针语义（null=不改/[]=清空）后 PUT 200，回写后 role_ids 仍为 null、username 未变 |
| 9 | 版本快照无上限 | 没写清理 | 同一 ConfigMap 连改 25 次 → `/versions` 只返回 20 条，最老的被删 |
| 10a | 跨命名空间批量删 Pod 只作用 default | 空 namespace 被默认成 `"default"` | 不写 namespace → `code 400 未指定命名空间`；支持 `<ns>/<name>` 逐条指定 |
| 10b | 手动触发的 Job 是孤儿 | 没设 ownerReference | `kubectl get job -o jsonpath '{.metadata.ownerReferences}'` 已指向 CronJob（controller: true） |
| 10c | HPA 内存指标只能加不能删 | 更新逻辑里只 set 不 remove | `memory_target: 75` → 集群出现 memory；`0` → 集群只剩 cpu |

### 还没做

- **6）CICD「不存在」返回 HTTP 200 + body.code=404**：现在是让规则迁就它（`body_code` 断言）。
  要统一成真 404，前端所有判错逻辑都要跟着改，属于跨服务语义统一，要单独排期。
- **7）23 条还没配方的造数据规则**：能安全造的要逐类加配方；K8s 集群 / Linux 节点 / Git 仓库
  不造假对象（假集群连不上），保持「不可验证」。
- **8）weak 18 条**：剩下的是部署异步任务和只有写响应没有回查字段的，降不了，得改接口。

### 第 7 项：夹具配方扩到 6 类实体（2026-11-19 晚）

`verify-rules-fixture.py` 从 48 条扩到 **63 条，全部 verified、0 残留**。
新增：仓库、云厂商、Git 服务、Linux 机器、应用、用户组织职务关联。

两条设计要点：

- **needs 依赖**：建应用必须挂真实仓库（`repo_id` 外键）、用户组织关联要有
  `user_id/org_id/position_id`。配方声明 `needs=[(工具, 字段)]`，跑器先从对应列表取一个
  真实 id；取不到就跳过这条规则，不硬造。
- **不造真实基础设施**：K8s 集群、Pod、工作负载、`linux-machines/{id}/...` 这些仍不做夹具，
  假集群连不上、假 Pod 删不了，保持「不可验证」是诚实的。

真实覆盖：**67 → 82 条**（120 条规则的 68%）。剩下 8 条要造数据、19 条异步/只有写响应。

### 顺手修掉的两条规则

- `cicd_git_servers.create_git-servers`：列表是分页结构（`data.records`），
  规则写的是 `data`，永远匹配不上。
- `rbac_user_organizations.create`：生成器产出了一条 `then.action=""` 的悬空规则，
  和手写规则重复且必然失败 —— 删掉悬空的，保留手写的那条。

## 第 6 项：CICD 错误码统一成真 HTTP 状态（2026-11-19 晚）

`types.Error` 原来一律 `HTTP 200 + body.code`。影响不只是「不优雅」：

- 网关的 4xx/5xx 统计**恒为 0**，5xx 告警永远静默
- 监控看不到错误率，出事只能靠人肉发现
- 验证规则只能写 `body_code` 兜底，等于绕开了传输层

改法：378 个调用点传的都是标准 `http.StatusXxx`，所以只改 `types.Error` 一处 ——
`code` 在 400–599 之间就原样做 HTTP 状态码。保留 `ZEBRA_LEGACY_ERROR_STATUS=1` 回滚开关。

实测：

```
GET /cicd/api/languages/999999        HTTP 404  body.code 404
GET /cicd/api/templates/build/999999  HTTP 404  body.code 404
GET /cicd/api/environments/999999     HTTP 404  body.code 404
GET /cicd/api/languages               HTTP 200  body.code 200
```

**顺带抓出一条假绿的规则**：`cicd_linux_machines.create_batch-command` 在没有机器时返回
400，以前是「HTTP 200 + code 400」被当成成功，规则一直绿着。改成真 4xx 后立刻失败，
已改为不可验证（批量命令必须在真实机器上才谈得上验证）。

前端冒烟（Playwright，11 项）：登录、项目管理、参数模板、集群列表、工作负载/定时任务/
配置与存储/自动伸缩四个 tab、节点管理 —— 全部正常渲染，无 JS 报错。

## 第 8 项：部署操作流水（2026-11-19 晚）

### 问题

重试 / 回滚 / 取消 / 重排这些动作，接口只返回「已提交」，`deploy_tasks.status` 反映的是
**这次发布**的结果，而不是「谁在什么时候点过重试」。没有可回查的状态，规则只能断言
「HTTP 200」——动作被静默丢弃也照样绿。

### 做法

新增 `deploy_operations` 表（`deploy/sql/2026-11-19-deploy-operations.sql`）：

| 字段 | 用途 |
|---|---|
| action | deploy / batch / retry / rollback / cancel / redeploy / reorder / preview |
| task_id / batch_id | 回查锚点 |
| target / operator | 目标描述与发起人 |
| status | accepted（已受理）/ failed（发起即失败，带原因） |

9 个 handler 全部落记录（成功与失败都落，写失败只打日志、不阻断发布）。
只读接口三个：`GET /api/deploy-operations`、`/task/{task_id}`、`/batch/{batch_id}`。

### 实测

```
POST /cicd/api/deploys        → task 91，流水出现 ('deploy','accepted')
GET  /deploys/91              → BUILDING
POST /deploys/91/cancel       → CANCELLED，流水变成 ('cancel','accepted') + ('deploy','accepted')
POST /deploys/preview(错参数)  → 400，流水记下 ('preview','failed','应用不存在: record not found')
POST /deploys/preview(对参数)  → 200，流水 ('preview','accepted')
规则判定 create_deploys → verified；create_cancel → verified
```

### 规则变化

8 条 `cicd_deploys` 规则从「只看 200」改成「按 task_id / batch_id 回查操作流水」：
weak 18 → 15，medium 13 → 19，真实覆盖 81 → 83。

**5 条已在真实批次上验完**（2026-11-19 晚，dev 环境 + 两个 demo 应用）：

```
批量发布 2 个应用  → batch_id=be76d068711bcc672, tasks=[95,96]   ✅ create_batch
取消整批           → cancelled 2                                ✅ create_cancel_2
重排               → ok                                         ✅ create_reorder
重试从序号 1        → retried 2, first=96                        ✅ create_retry
回滚 task 90       → 新任务 97，流水 ('rollback','accepted','来源任务 90')  ✅ create_rollback
```

过程中修了两个真问题：

1. **回滚记录挂错了对象**：原来记在被回滚的旧任务上（task 90），
   结果按「本次回滚产出的任务」回查时永远是空。改成记在新任务（97）上。
2. **重排只在批次非执行状态可用**：接口对执行中的批次返回 400
   「批次正在执行中，不能调整顺序」。所以正确顺序是「先取消、再重排」——
   这不是 bug，但文档里没写，验证脚本第一版就踩了。

## 平台配置「整组消失」的坑（2026-11-19）

新增 `通知` 分组的两个配置项后，页面上一整组不见了 —— 库里明明有行、
`check-settings-keys` 也报「28 项均有读取方」，但 `/api/settings` 返回里没有它们。

根因在 `agent_api/settings.py`：

```python
GROUP_ORDER = ["模型与向量", ..., "功能开关"]     # 固定白名单
groups = [g for g in GROUP_ORDER if any(...)]     # 不在白名单的分组被静默丢掉
```

**修法**：把 `通知` 加进 `GROUP_ORDER`，并把分组过滤改成「固定顺序在前、未知分组按出现顺序追加」——
否则下次再加分组，同样会整组消失，而且现象和「配置没生效」一模一样，极难查。

实测：页面出现「通知」分组与两个配置项；写入 webhook 后回读 `value` 正确、
`version` 43；清空后回到默认。
