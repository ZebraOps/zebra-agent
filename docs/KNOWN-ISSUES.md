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
| R3 | 中 | 跨分组创建同名角色 → 500 | API 只校验「分组内唯一」(`roles.py:54`)，但 `roles.role_name` 是全局 unique | `UniqueViolation: duplicate key ... "ix_roles_role_name"` |
| R4 | 中 | 库里存在非数字工号时，创建用户必 500 | `app/crud/user.py:94` 用 `cast(Integer)` 取最大工号 | `InvalidTextRepresentation: invalid input syntax for type integer: "EMP001"` |
| R5 | 低 | 401 丢 `WWW-Authenticate`；422 返回 `{"detail":[...]}`，与全局 `{code,message,data}` 信封不一致 | `main.py:167-180` 自定义异常handler 丢 `exc.headers` | 前端需兼容两种结构 |

## ZebraRAG（12 条）

| # | 级别 | 现象 | 位置 | 证据 |
|---|---|---|---|---|
| G1 | ✅ 已修 | 高 | **分块重叠完全无效**：`start = end - overlap` 紧接着被 `if start < end: start = end` 覆盖 | `app/core/rag/chunking.py:78-81` | `TextChunker(20,5).chunk_text(<60字>)` → `[0:20][20:40][40:60]`，不共享字符 |
| G2 | 中 | `chunk_overlap=0` 被静默替换成 50 | `chunking.py:20` `chunk_overlap or settings.CHUNK_OVERLAP` | `TextChunker(chunk_overlap=0).chunk_overlap == 50` |
| G3 | 中 | 单块可能超过 `chunk_size` | `_find_sentence_boundary` 从 `start+chunk_size` **向后**找边界 | `chunk_size=10` + `"A"*10+"B"*12+"。"` → 单块 23 字符 |
| G4 | 低 | 空内容产出空块并入库 | `chunk_text("   ")` → `[{"content": ""}]` | 无校验 |
| G5 | ✅ 已修 | 高 | `doc_types` 无匹配时**过滤条件被静默丢弃** → 返回全库块（跨知识库泄漏） | `retrieval.py:52` 的 `if doc_ids:` | 传不存在的类型 → 返回所有块 |
| G6 | 中 | `top_k` 在 API 层校验后被忽略，永远用 `settings.TOP_K=10` | `query.py` 未把 `top_k` 传进 `RAGPipeline.query` | `top_k=1` 仍返回 3 条来源 |
| G7 | 中 | 不存在的 `collection_id` → 500（应 404/400） | `POST /api/documents` 未处理 FK 错误 | `ForeignKeyViolationError` |
| G8 | 中 | 删知识库后文档变孤儿，`chunks.collection_id` 仍指向已删 ID | `DELETE /api/collections/{id}` | 返回 200，但归属丢失 |
| G9 | 中 | 同一文档重复入库 → 块翻倍，检索返回重复文本 | `process_document` 只追加 | 两次调用 → 两倍行 |
| G10 | 中 | 空查询向量 → 500 | `search_similar_chunks([])` | `vector must have at least 1 dimension` |
| G11 | 低 | 未找到返回 HTTP **200** + body `code:404` | documents / collections 均如此 | 与 REST 语义不符 |
| G12 | 低 | 无重复抑制；`select(func.count()).select_from(query)` 触发 SQLAlchemy 弃用告警 | `documents.py:83` | 2.1 将移除 |

## ZebraGateway（7 条）

| # | 级别 | 现象 | 位置 | 证据 |
|---|---|---|---|---|
| W1 | ✅ 已修 | 高 | **路由前缀无边界判断**：`/rbac` 会吃掉 `/rbacx/users`，上游收到 `/apix/users` | `internal/router/manager.go:118,166` | `TestServeProxy/前缀无边界匹配` |
| W2 | 中 | `X-Forwarded-Host` 被写成**上游**地址，不是真实 Host | `internal/middleware/proxy.go:63-68`（Director 先改了 `req.Host`） | `TestProxyHandlerForwardsMethodBodyAndHeaders` |
| W3 | 中 | `UpdateRoute` 把任何 DB 错误映射成 404，故障被掩盖 | `internal/handler/route.go:114-117` | 断连时返回「路由不存在」 |
| W4 | 中 | `UpdateRoute` 响应返回**更新前**的旧数据；`Reload()` 错误被吞 | `handler/route.go:136-141` | `Updates(map)` 不回填结构体 |
| W5 | 低 | 删除不存在的记录仍返回 200 success | `handler/route.go:161,307` 不检查 `RowsAffected` | `TestDeleteMissingRowReturnsOK` |
| W6 | 低 | `DiscoverRBACService` 在 client 为 nil 时 panic | `pkg/nacos/config.go:137` | nil pointer dereference |
| W7 | 卫生 | `.gitignore` 的 `cache/` 连带忽略 `pkg/cache/` | `.gitignore:55` | **已修**：改成 `/cache/` |

## ZebraCICD（9 条）

| # | 级别 | 现象 | 位置 | 证据 |
|---|---|---|---|---|
| C1 | ✅ 已修 | 高 | **镜像 tag 改写破坏带端口的 registry**：`registry:5000/zebra/api:1.0` → `registry:20241104` | `internal/service/deployService.go:582-587` `strings.Split(image,":")[0]` | 实测下发错误镜像 |
| C2 | ✅ 已修 | 高 | digest 引用被改写：`api@sha256:deadbeef` → `api@sha256:20241104` | 同上 | 非法镜像引用 |
| C3 | ✅ 已修 | 高 | Jenkins Job 参数默认值错位：`TARGET_BRANCH` 默认值=仓库 URL，`Repo_URL`=镜像 tag | `deployService.go:742` Sprintf 参数顺序 | 渲染出的 XML 可见 |
| C4 | 中 | 模板缺 `spec.selector` → panic | `deployService.go:598` 无条件解引用 | nil pointer |
| C5 | ✅ 已修 | 中 | `envFrom` 用 `secretRef` → panic | `deployService.go:616-624` 无条件解引用 `e.ConfigMapRef` | nil pointer |
| C6 | 低 | `GetDeploymentHandler` 缺 deployment 名前置校验（另两个 handler 都有） | `k8sApi.go:388` | 空名 → 500 而非 400 |
| C7 | 中 | Harbor/GitLab 客户端不校验 HTTP 状态码：401/500 时返回 `err=nil, tags=[]`，把鉴权失败误报成「镜像未推送」 | `harbor.go:33`、`gitlab.go:96` | 错误语义被反转 |
| C8 | 低 | `LoadRedisPassword` 忽略默认值，与其他 `Load*` 语义不一致 | `cicd_config.go:177` | 空串 |
| C9 | 设计 | **没有独立状态机**：状态靠 `updateTaskStatus` 直接赋值，除 `SUCCESS` 幂等短路外无非法跳转校验 | `deployService.go` | 「非法跳转被拒」无实现可测 |

---

## 下一步建议

1. **先修高（9 条）**：R1、R2、G1、G5、W1、C1、C2、C3 —— 都是正常操作就出错，且每条都有现成用例，修完把 xfail 去掉即可。
2. **再修「错误被掩盖」类**（W2、W3、W4、C7）：这类不报错但让排障方向跑偏，比 500 更贵。
3. **G1 与 G9 要一起修**：分块重叠本来就是为了让重复入库的块能被识别，重叠失效时重复入库只会更难发现。
4. C9 的状态机如果要补，先在 ZebraCICD 里定义状态迁移表，再让 `updateTaskStatus` 唯一入口校验——现在改会牵动 worker 全链路。
