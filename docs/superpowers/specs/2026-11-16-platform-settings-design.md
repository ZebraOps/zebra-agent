# 平台全局配置中心 设计方案

- 日期：2026-11-16
- 状态：P1 已实施（2026-11-16）
- 目标读者：大明

## 1. 意图

现在改一个配置要动文件 + 重启服务：

```
改 MIN_SCORE      → 编辑 ZebraRAG/app/core/config.py 默认值 或 stack.env → kill 4124 → 重启
改模型            → 编辑 deploy/local/stack.env → kill 4124 → 重启
改上传上限        → 改 upload.py 常量 → 重启
```

这有三个问题：**只能开发者做**（运维值班的人改不了）、**改完要重启**（发布窗口外不敢动）、**没有留痕**（谁在什么时候把阈值从 0.45 改成 0.3，无从查）。

目标：一个「平台设置」页面，覆盖**模型通道 / 检索参数 / 上传限额 / 功能开关**四类，改完热生效、全程留痕、敏感值只写不读。

## 2. 目标 · 非目标 · 反目标

**目标**

1. 页面化：分组表单，每项带默认值、当前值、来源、一句白话说明
2. 动态生效：服务端 30 秒内拿到新值，**不重启、不发版**
3. 可回滚：每项可「恢复默认」；每次修改留一条 before/after
4. 敏感值：API key 只写不读（返回 `••••54ae`），任何接口都不回明文给前端
5. 兜底：配置服务挂了，服务仍能用文件/环境变量正常启动

**非目标**

- 不做「任意 YAML 注入」（会把配置变成代码，反而更危险）
- 不做按环境/按项目覆盖（P2；P1 只有全局单例）
- 不接管小马已有「模型配置」页（那边管多模型选择，这里只管 RAG 用哪条通道，两者用一句话互链）
- 不做配置灰度（同一时刻只有一份生效值）

**反目标（做成这样就等于失败）**

- 变成一堆 `key=value` 文本框，用户还得去翻代码知道 `MIN_SCORE` 是什么
- 保存后提示「成功」但服务读不到（假成功，比不能改更糟）
- 为了「完整」把 CICD/RBAC 的所有参数都塞进来（P1 只做 RAG + 通用开关）
- 敏感值在列表、日志、审计里出现明文

## 3. 现状取证（2026-11-16）

| 事实 | 命令 / 位置 | 结论 |
|---|---|---|
| RAG 有 14 个可调项 | `ZebraRAG/app/core/config.py:26-58` | LLM 5 项、embedding 3 项、检索 3 项、切片 2 项、服务 1 项 |
| 上传上限是硬编码常量 | `endpoints/upload.py:26` `MAX_BYTES = 20MB`；`chunks.py:25` `MAX_ZIP_ENTRIES = 50` | 改要动代码 → 应进配置 |
| 小马的模型通道在库里 | `agent_model` 表（#43 deepseek / #464 glm-5.2 / #5 stub） | 已是页面化管理，不动 |
| RAG 的 key 是 stack.env 里的独立副本 | `deploy/local/stack.env:46-59` | 与小马 key 会不一致 → 收敛到一处 |
| 平台控制面已有 RBAC 鉴权 | `agent_api/auth.py:49` `PERMS`（虚拟 URI `/__agent_*`） | 新增权限点沿用同一套 |
| agent_api 连 zebra_cicd 库 | `agent_api/app.py` | 配置表放这里，服务侧用 HTTP 拉，不跨库 |

## 4. 信息架构

页面 `/settings`，四个分组（Tab 或锚点）：

| 分组 | 键 | 谁来改 |
|---|---|---|
| 模型与向量 | `rag.llm.endpoint` / `rag.llm.model` / `rag.llm.api_key`(敏感) / `rag.embedding.model` / `rag.embedding.dim` | 换模型/换 key 时 |
| 检索与答案 | `rag.min_score` / `rag.top_k` / `rag.llm.temperature` / `rag.llm.max_tokens` | 调准不准、调长答案 |
| 入库与切片 | `rag.chunk_size` / `rag.chunk_overlap` / `rag.upload.max_mb` / `rag.upload.max_zip_entries` | 调切片、放开上传 |
| 功能开关 | `feature.rag.enabled` / `feature.agent.write_enabled` / `feature.deploy.auto_rollback_default` | 关掉某块功能 |

每项记录：`key / label / 分组 / 类型 / 当前值 / 默认值 / 来源 / 是否敏感 / 说明 / 可选值 / 更新人 / 更新时间`。

## 5. 存储

`zebra_cicd` 库新增两张表（`db/settings_schema.sql`）：

```sql
CREATE TABLE IF NOT EXISTS platform_config (
  key           text PRIMARY KEY,        -- rag.min_score
  group_key     text NOT NULL,           -- rag-retrieval
  label         text NOT NULL,           -- 相似度阈值
  value         text,                    -- NULL = 用默认值
  default_value text,
  value_type    text NOT NULL,           -- text|int|float|bool|secret|json
  choices       jsonb,                   -- 可选枚举
  secret        boolean NOT NULL DEFAULT false,
  description   text,
  updated_by    text,
  updated_at    timestamptz
);

CREATE TABLE IF NOT EXISTS platform_config_audit (
  id bigserial PRIMARY KEY,
  key text NOT NULL,
  old_value text,
  new_value text,
  masked boolean NOT NULL DEFAULT false, -- 敏感项只记「已修改」，不记值
  actor text,
  created_at timestamptz NOT NULL DEFAULT now()
);
```

**为什么值用 text 而不是 jsonb**：配置项类型五花八门，text + `value_type` 校验比 jsonb 里塞异构值更好排错；读的时候按类型转换，转不了就报错（而不是静默用错的类型）。

## 6. 接口

### 面向页面（经网关 `/agent/api`，RBAC 权限点）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/settings` | 全部分组 + 项；敏感项返回 `masked_value`（`••••54ae`）+ `has_value` |
| PUT | `/api/settings` | 批量更新 `{items:[{key,value}]}`；**secret 项传 `null` 表示不修改** |
| POST | `/api/settings/{key}/reset` | 恢复默认（value=NULL） |
| GET | `/api/settings/audit?key=` | 变更历史 |

### 面向服务（内网直连，`X-Internal-Token`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/internal/settings/effective?service=rag` | 返回 `{key: value}`，**含敏感值明文**；只认 token，不认用户 JWT |

内部 token 放 `deploy/.env` 的 `ZEBRA_INTERNAL_TOKEN`，agent_api 与各服务共用；未配置时内部端点**直接 503**（fail-closed，不能因为没配 token 就变成没人保护的配置泄露口）。

## 7. 热生效机制

```
服务启动 → 读 env/文件（保底）→ GET /internal/settings/effective
        → 后台线程每 30s 拉一次（失败静默重试，保留上一份）
        → 取值时按 overlay 覆盖 settings 字段
```

- **30 秒是刻意的**：更短对控制面是压力，更长用户会觉得「改了没生效」
- 页面在保存成功后明确写「约 30 秒内生效」，并提供「上次拉取时间」（服务上报或页面轮询 `effective` 的 `version`）
- 拉不到配置 **不阻塞启动**，只在 `/health` 里带 `config_source=file`
- 值校验失败（如 `min_score="abc"`）→ 服务端拒写（写接口做类型校验），而不是存进去等运行时炸

## 8. 会静默失败的坑（实施时必须处理）

1. **假成功**：写库成功但服务没拉到 → 页面要能证明「服务已生效」。做法：`platform_config` 加 `version`（每次写 +1），服务上报自己拉到的 version，页面显示「服务当前 version=N，最新 M」。
2. **敏感值泄露**：审计表、日志、`GET /settings` 都不能出现明文；内部端点必须 token 保护且只在 127.0.0.1/内网。
3. **类型漂移**：`min_score` 存成 `"0.45"` 再读成 float 没问题，但 `top_k` 存成 `"10 "` 会 500 —— 写入时 `strip()` + 类型转换校验。
4. **改 embedding 模型不重建**：维度变了照样写库，检索时才报错。页面在这一项旁边常驻提示「改后必须重建全部切片」，并在保存时二次确认。
5. **服务重启后回到文件值**：如果内部端点挂了，服务用文件值 —— 页面要显示「服务当前用文件配置」，而不是假装生效。
6. **并发写**：两个管理员同时改同一项 → 后写覆盖先写。P1 只在审计里留两条记录并标 `old_value`，不做乐观锁（P2 加 `version` 条件更新）。

## 9. 分期

**P1（本次）**

- 建表 + 种子（把 stack.env 里那 6 行搬进库，key 用同一份）
- agent_api：`GET/PUT /api/settings`、`reset`、`audit`、`/internal/settings/effective`
- RAG：`remote_config` 热加载（30s），覆盖 LLM/embedding/检索/上传上限
- 前端 `/settings` 页 + 菜单 + 组件点 + 功能点 `settings:read|write`
- 验收：页面改 `MIN_SCORE` → 30s 内拒答行为变化；改模型 → 下一条问答走新模型；`api_key` 全程只见掩码

**P2（后续，不在本次）**

- CICD 的发布策略开关接入（自动回滚默认值、健康检查范围、批量上限）
- 按环境/项目覆盖；配置版本号 + 乐观锁；导入导出
- 配置变更与事件中心联动（可疑改动作一条事件）

## 10. 需要你决定的事

1. **RAG 的 key 是否收敛到 `agent_model` 表**（跟小马共用一处，改一次两边都生效）还是继续各存一份？
   - A（推荐）：收敛 —— 页面选「用哪条模型通道」，key 在模型配置页维护一次
   - B：各存一份 —— 现在这样，但页面要提示「与模型配置不一致」
2. **`feature.rag.enabled=false` 的语义**：是「知识库页面直接禁用」还是「只禁用问答、保留文档管理」？我倾向后者（禁上传/检索，保留浏览）。

## 11. 工作量

| 项 | 估时 |
|---|---|
| 建表 + 种子 + 类型校验 | 0.5 天 |
| agent_api settings 模块（含内部端点 + 审计） | 1 天 |
| RAG 热加载 + 四处取值点改造 | 0.5 天 |
| 前端设置页（四组表单 + 掩码 + 生效状态） | 1 天 |
| 权限点 + 菜单 + 验收脚本 | 0.5 天 |
| 合计 | **3.5 天**（本轮先交付 P1 全量，预计一次会话内跑通主链路） |

## 12. P1 实施结果（实测）

### 存档与接口

`db/settings_schema.sql`（可重复执行）+ 17 个种子项；`agent_api/settings.py`（约 300 行）：
`GET/PUT /api/settings`、`POST /api/settings/{key}/reset`、`GET /api/settings/audit`、
`GET /internal/settings/effective`（`X-Internal-Token`，未配 token 直接 503）。

**接口一律返回平台信封 `{code,message,data}`**：前端 axios 拦截器只把 `code==200` 当成功，
裸 JSON 会被判错并 reject —— 页面表现就是「读不到平台配置」，而接口 HTTP 200。这个坑在发布中心踩过一次，这次直接照做。

### 热生效（实测时间）

| 动作 | 生效延迟 | 判据 |
|---|---|---|
| `rag.min_score` 0.45 → 0.95 | 31s 内开始拒答 | `/rag/query` 返回 `refused=true`，`best_score=0.7695` |
| 恢复默认 | 65s 内恢复 | 同问题重新出答案 |
| `feature.rag.enabled=false` | 10s 内 503 | `知识库已被管理员在「平台设置 → 功能开关」关闭` |
| `feature.rag.enabled=true` | 30s 内 200 | 恢复正常问答 |

`/rag/health` 现在带 `config_source`（platform/file）、`config_version`、`config_last_ok`、`config_error`。
**没有这几个字段时「改了没生效」只能靠猜**；现在能一眼看出服务拉到哪个版本。

### 两个真 bug（实施中暴露）

1. **`bool` 类型被当字符串赋值**：`bool("false") == True`，于是「关掉知识库」等于「一直开着」。
   修：`_apply()` 对 bool 单独解析 `1/true/yes/on`。
2. **`update_items` 里 UPDATE 后直接 `fetchone()`**：UPDATE 不返回结果集 → `ProgrammingError`，接口 500。
   修：无论有没有变更都单独 `SELECT version`。

### 与设计的偏离

- **`feature.agent.write_enabled` / `feature.deploy.auto_rollback_default` P1 未接线**：
  为避免「页面上能改、实际不生效」的假承诺，这两项在库里已改名为「（P2 未接入）」并在说明里写明。
- **页面只显示库里的版本号，还没显示「服务已生效版本」**：服务侧已上报（`/rag/health`），
  页面联动放 P2（需要跨服务读 health，或让控制面缓存各服务的上报）。
- **agent_api 的 `/api/settings` 还没进 RBAC 功能点表**：超管（`permissions.all`）可用；
  非超管访问会被 `agent_api` 的 `require('settings:read')` 挡住，属预期，但要真正授给某个角色还需建
  `(GET,/__settings_read)`、`(POST,/__settings_write)` 两条功能点。

### 已知限制

1. **配置只覆盖 RAG**：CICD 的发布策略、批次上限、RBAC 的密码策略都还没接（P2）。
2. **`rag.chunk_size/overlap` 只影响新切片**：已入库的块不会自动重建，改完要重新发布那篇文档（已写进该项说明）。
3. **换 embedding 模型/维度不会自动重建**：页面照实存值，重建要手动跑 `POST /documents/{id}/process`。
4. **并发写没有乐观锁**：两个管理员同时改同一项，后写覆盖先写，审计里留两行。
5. **敏感值明文只在内网 `/internal` 端点**，需要 `ZEBRA_INTERNAL_TOKEN`；该 token 与用户 JWT 无关，轮换要改 `stack.env` 并重启 agent_api + RAG。

## 13. P1.1（同日）：按「别过度设计」收敛后的实际交付

上一版方案里的 schema 注册、GitOps、vault、乐观锁、敏感组审批**全部砍掉**——5 个服务、1 个管理员、
还没上线的平台不需要这些。只做四件事：

### 13.1 接入真实配置项（4 项）

| key | 分组 | 落在哪 | 默认 | 需重启 |
|---|---|---|---|---|
| `cicd.deploy.max_batch_size` | 发布策略 | `internal/api/deployApi.go` 批量入口 | 20 | 否 |
| `cicd.task.stale_timeout_minutes` | 发布策略 | `main.go` 僵死任务回收 | 40 | **是** |
| `rbac.password.min_length` | 权限与会话 | `endpoints/users.py` 改密码 | 6 | 否 |
| `rbac.access_token_expire_minutes` | 权限与会话 | `endpoints/login.py`（3 处登录） | 11520 | 否 |

读法各写一份最小客户端：RBAC 的 `app/core/platform_config.py`（TTL 30s，按需拉）、
CICD 的 `internal/platformconfig/config.go`（同）。**没有后台线程、没有 schema 注册**——
只有少数几个值要热改，请求到来时按 TTL 判断就够。

实测：批量上限设 2 → 发 3 个应用 `{"code":400,"message":"一次最多批量发布 2 个应用（本次 3 个），请拆成多批"}`；
密码最短设 8 → 改 7 位密码 `400 新密码至少 8 位`；token 有效期设 5 → 新签到 token 剩 5 分钟，恢复后 11520。

### 13.2 `restart_required`

`platform_config.restart_required`，页面对该行显示红色「需重启」+「保存后需重启服务才生效」。
目前只有僵死任务阈值是 true（它被 `main.go` 的定时循环读取）。

### 13.3 共用 key 收敛到一处

`assistant/model_cli.py` 加 `_platform_key(base_url)`：模型的 `base_url` 与 `rag.llm.endpoint`
同源（比较时去掉末尾 `/v1`）时，key 取 `platform_config.rag.llm.api_key`，否则回落 `agent_model.key_cipher`。
实测：把平台里的 key 换成哨兵值 → `config_for(464)` 读到哨兵；`config_for(43)`（DeepSeek，不同源）仍用自己的 key。

**两个坑**：
- 平台配置里没改过的项 `value` 是 NULL，必须 `COALESCE(value, default_value)`，否则地址比不出、静默回落旧密文；
- 两个地址的写法差一个 `/v1`（对话侧不带、`agent_model.base_url` 带），比较前必须归一，否则永远匹配不上。

### 13.4 一致性与防漂移

`deploy/scripts/check-settings-keys.py`（已接进 `check-all`）：扫三个服务的代码，
双向校验「库里有行没人读」与「代码读了库里没行」。已接线的 19 项全绿；
`feature.agent.write_enabled`、`feature.deploy.auto_rollback_default` 在 `KNOWN_UNCONNECTED` 里
作为**已知未接线**打印告警（页面也标了「P2 未接入」），接线后从清单删除即开始强校验。

### 13.5 仍然不做

schema 注册表、配置版本/乐观锁、GitOps 导出、vault、审批门禁、按环境覆盖。
真要做的判据：**「大明自己能不能 10 分钟加一个新配置项并确认生效」**——现在需要加一行 SQL + 一处读取代码，
仍是开发者动作；等这个痛点真实出现再加「页面新增配置项」的自助入口。
