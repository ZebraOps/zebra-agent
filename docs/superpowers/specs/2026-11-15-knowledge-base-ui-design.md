# 知识库（RAG）前端模块 · 设计文档

日期：2026-11-15（2026-11-15 更新：P1/P2 实现完成，见第 13 节）
状态：**P1 + P2 已落地**（2026-11-15）；P3（上传以外的解析增强、切片预览、命中率调试）未做
适用范围：`ZebraAdmin` 新增「知识库」模块；`ZebraRAG` 仅在 P2/P3 有少量改动

---

## 1. 意图与为什么

RAG（`ZebraRAG`，4124）已经在跑，接口也在网关上通了，**但平台里没有一处能让人碰它**：

```
前端 views/           agent error gateway home login org permission publish   ← 没有 knowledge
路由 routes.tsx       搜 "rag" / "knowledge" → 0 命中
菜单表 menus          「知识」「rag」→ 0 行
vite 代理             /rbac /admin /cicd /assistant /agent/api → 没有 /rag
functions 表          uri like '/rag/%' → 0 条
```

结果是：SOP、故障复盘、最佳实践**无法录入**，值班人**无法查询**，只有小马内部一个
`rag_query` 工具能问——而它用的语料永远是空的。

这个模块要解决的就是这件事：让知识能被**录进去**、被**查到**、并在查的时候**看得见出处**。

## 2. 目标 / 非目标 / 反目标

**目标**

- 值班人能在页面里提问，拿到答案 + 可点开的出处（文档正文定位到段落）；
- 内容维护者能新建/编辑/发布/归档文档，字段与 RAG 模型一致（类型、状态、严重级别、标签、所属集合）；
- 平台管理员能管理集合（embedding 模型、chunk_size、overlap）并看到集合里的文档数；
- 权限与其他模块一致：菜单 + 按钮组件 + 功能点三层，无权限不渲染（不是置灰）；
- 所有写操作走网关与 RBAC，不出现前端直连 4124。

**非目标（本期不做）**

- 文件上传解析（PDF/Word/MD）——RAG 现在只接受 JSON 文本，加解析是独立工作量；
- 文档版本历史与回滚（RAG 侧没有版本表）；
- 按集合做数据级权限隔离（等第 8 节的决定）；
- 向量库运维界面（重建索引、切换向量维度）；
- 把知识库做成对话式小马的替代品——两者是「查现成答案」与「边查边行动」的分工。

**反目标（做成了也算失败）**

- 做成「一个 Textarea + 一张表格」的 CRUD 壳：录不进结构化字段，检索也不知道该按什么过滤；
- 答案不带出处，或出处只有一个 `doc_id`（等于让人自己去库里查）；
- 检索页把 12k 字符的原文整篇渲染出来，答案被挤到折叠区以下；
- 为了「看着完整」把上传、版本、批量导入一次性塞进第一版，结果三周不能交付。

## 3. 现状取证（2026-11-15 实测，别再重查）

**接口（11 个，全部走网关 `/rag` → `4124`，rewrite=`/api`）**

| 资源 | 方法 | 路径 | 备注 |
|---|---|---|---|
| collections | GET | `/rag/collections` | 分页 `page`（**1 起**）/`size`（≤100） |
| collections | POST | `/rag/collections` | `name`(≤100) / `description` / `embedding_model` / `chunk_size`=500 / `chunk_overlap`=50 |
| collections | GET/PUT/DELETE | `/rag/collections/{id}` | — |
| documents | GET | `/rag/documents` | 分页 `page`/`size`；**过滤只有** `doc_type` `status` `severity` `collection_id` `org_id`，**没有关键字搜索** |
| documents | POST | `/rag/documents` | `title`(≤200) / `content` / `doc_type`(incident\|sop\|guide\|best_practice) / `status`(draft\|published\|archived) / `severity`(P0–P3) / `affected_systems[]` / `tags[]` / `org_id` / `collection_id` |
| documents | GET/PUT/DELETE | `/rag/documents/{doc_id}` | PUT 是部分更新（字段皆可选） |
| query | POST | `/rag/query` | `question` / `collection_ids[]` / `doc_types[]` / `top_k`(1–20，默认 10) → `answer` / `sources[]` / `query_id` |

**链路**

```
4121 网关  GET /rag/collections → 200 {"total":1,"records":[{name:"ops-sop",…}]}   ✅
18080 边缘 GET /rag/collections → 200                                              ✅
4120 dev   GET /rag/collections → 200 但 body 是 index.html（SPA 回退）            ❌ 缺代理
```

**数据**：`zebra_rag` 里 1 个集合 `ops-sop`（运维 SOP，text-embedding-3-small，chunk 500/50）；
3 篇文档全是「重启服务 SOP」（v1/v2 `draft`、v3 `processed`，各 195 字符），**但只有 1 个 chunk**
（`doc_id=3`，194 字符，带 1536 维向量）。也就是说：检索面只有一段话，
问「怎么重启服务」可能命中，问别的必然空——不是检索坏了，是语料只有这些。

**已知数据不一致（做页面时会撞上）**：`documents.status` 里出现了 `processed`（RAG 处理完写入的），
而 `DocumentCreate/Update` 的校验只允许 `draft|published|archived`。所以：
① 那行文档只要用 PUT 传 `status` 就会 422；② 前端状态下拉的枚举要按**库里的实际值**来定，
否则「处理中」这类文档在页面上没有可显示的徽标。这一条要么在 P2 统一枚举（推荐：
`draft/processing/processed/published/archived`），要么前端只做展示映射、不回传未知值。

**权限**：`functions` 表 0 条 `/rag/*`；`POST /rbac/functions/sync` **只读 CICD 的
`/cicd/api/meta/routes`**，RAG 路由进不来。所以现状是：**RAG 的写接口对非超管一律 403**。

**前端可用件**：`react-markdown@10` 已在依赖里（渲染答案与正文，不用新装）；CodeMirror 也可复用为纯文本编辑。

## 4. 信息架构

```
知识库                                   ← 新增一级菜单（与「智能运维」平级）
├─ 知识检索   /knowledge/search          问答 + 出处
├─ 文档管理   /knowledge/documents       列表 / 筛选 / 新建 / 编辑 / 发布 / 归档 / 删除
└─ 集合管理   /knowledge/collections     列表 / 新建 / 编辑 / 删除（看文档数）
```

切三页的理由：**三种人、三种频次**——检索是值班人天天用，文档是内容维护者每周动，
集合是平台管理员偶尔改一次。放一个页面里迟早要拆，不如一开始就按用途切。

不在 `智能运维` 下的理由：那个分组是「看现状 / 处理事件」，知识是**沉淀**，混在一起
会让人以为知识库也是实时数据。

## 5. 页面级设计

### 5.1 知识检索 `/knowledge/search`

**布局**：上半部提问区（输入框 + 集合多选 + top_k 档位），下半部「答案卡 + 出处列表」。
答案卡与出处**同屏**，答案在上、出处可折叠但默认展开 3 条。

| 元素 | 行为 | 判据 |
|---|---|---|
| 提问框 | 回车提交；提交中禁用并要求有最小 loading（200ms 内不出骨架，避免闪） | 空问题不发请求 |
| 集合筛选 | 默认「全部集合」；多选，传 `collection_ids` | 选 0 个 = 不传（后端按全部） |
| top_k | 三档：快（5）/ 标准（10）/ 细（20） | 与后端 1–20 对齐 |
| 答案卡 | `react-markdown` 渲染，代码块可复制；右上显示耗时与 `query_id` | 答案为空时显示「未检索到相关内容」而不是空白卡 |
| 出处列表 | 每条显示：文档标题 + 类型徽标 + `collection` + 命中片段（截前后 80 字）+ 「查看原文」 | 出处缺 `title` 时显示 `已删除（#id）` |
| 查看原文 | 抽屉里渲染整篇 Markdown（只读），并高亮命中的 chunk 位置（若有 `chunk_index`） | 抽屉可 Esc 关闭，滚动位置不被主页面带走 |

**空态三件**（必须各写一句）：数据库里一篇文档都没有时，提示「先到文档管理录入，或让管理员导入 SOP」，
不要只显示「无结果」；问题无命中时提示「换个说法 / 放宽集合范围」；服务 502 时提示「知识库服务未启动」。

### 5.2 文档管理 `/knowledge/documents`

`ProTable` + 左侧筛选区。列：标题 / 类型 / 状态 / 严重级别 / 集合 / 标签 / 更新时间 / 操作。

- **筛选**：类型、状态、严重级别、集合（下拉值由 collections 接口提供）。
  **注意接口没有关键字搜索**——P1 先做「标题前端过滤（当前页）」并在 UI 上标明「仅过滤当前页」，
  真正的 `q` 参数在 P2 补后端（见第 9 节）。
- **新建/编辑**：Drawer（宽 820）。字段：标题、类型、状态、严重级别、所属集合、标签（`Select mode=tags`）、
  影响系统（同上）、正文（CodeMirror 纯文本模式，右侧字数；>32k 字符提示「过长可能影响切片」）。
- **发布**：`draft → published` 单独一个按钮（不是编辑里改状态），因为这是「内容对外可用」的语义动作；
  `published → archived` 用 Popconfirm 二次确认。
- **删除**：Popconfirm + 显示标题；删除后提示「已删除，向量里仍保留旧 chunk 直到重建」——
  这条必须写进提示里，否则有人会以为删了就不再被检索到。
- 时长/字符数等统计不做（RAG 侧不返回）。

**验收判据**：新建一条 SOP → 列表出现 → 发布 → 检索页能用它答出一个问题并带该文档为出处。

### 5.3 集合管理 `/knowledge/collections`

表格 + 「新建集合」抽屉（`name` / `description` / `embedding_model` / `chunk_size` / `chunk_overlap`）。

- **embedding_model 是危险字段**：RAG 侧有 `EmbeddingDimensionError`（换模型可能改变向量维度），
  所以编辑时该字段只读+提示「换模型等于换向量空间，已有文档需要重建索引」，只允许新建时选。
- **文档数**：接口不返回 `doc_count`。P1 用一个 `GET /rag/documents?collection_id=X&size=1` 取 `total`
  （每行一次请求，集合数量少时可接受）；集合数 >20 时改成一次拉全量文档按 `collection_id` 分组（P2）。
- 删除集合：Popconfirm 说明「集合内文档会一起不可检索」，并要求输入集合名确认（破坏性动作）。

## 6. 接口 → 前端映射

新建 `src/service/api/knowledge/{collections,documents,query}.ts`，统一 `http` 封装（同 publish 模块）。

```ts
// 分页：page 从 1 起，size ≤ 100；返回 { total, records }
listCollections({ page, size })
createCollection(body)  updateCollection(id, body)  deleteCollection(id)
listDocuments({ page, size, doc_type?, status?, severity?, collection_id? })
createDocument(body)    updateDocument(id, body)    deleteDocument(id)
askKnowledge({ question, collection_ids?, doc_types?, top_k? })   // → { answer, sources, query_id }
```

**统一约束**：响应是 `{code,message,data}`，`code !== 200` 由拦截器抛错；不要自己判 HTTP 状态码
（平台错误响应恒为 HTTP 200 + body.code）。

## 7. 权限设计

**菜单**（`menus` 表，挂在新建的「知识库」父节点下）：`/knowledge/search`、`/knowledge/documents`、`/knowledge/collections`。

**按钮组件**（`staticComponents.ts` + `hasComp`）：

```
knowledge_doc_create  knowledge_doc_update  knowledge_doc_delete  knowledge_doc_publish
knowledge_collection_create  knowledge_collection_update  knowledge_collection_delete
```

**功能点**（`functions` 表，11 条 `/rag/*`，method 与上表一致）。这里有个**必须先修的前置缺陷**：

> `POST /rbac/functions/sync` 只读 CICD 的 `meta/routes`。RAG 的路由永远不会进 `functions`，
> 于是「给角色授权知识库写操作」这件事根本无从下手——非超管保存文档必 403。

两条路线（第 10 节给推荐）：**(A)** 给 RAG 加 `GET /api/meta/routes`，把同步脚本改成多源；
**(B)** 直接 SQL 插 11 行。A 一次投入长期对；B 快但下次 RAG 加接口又漏。

## 8. 关键技术约束与坑（都会静默失败）

1. **vite 必须补 `/rag` 代理**，否则本地开发页面拿到的是 `index.html`（HTTP 200！），
   报错表现为 `Unexpected token '<'`，极易误判成后端坏了。
2. **分页参数是 `page`（1 起）**，不是 `current`（RBAC 用 current，CICD 用 page，RAG 用 page）——
   三套并存，接错的表现是「第二页永远是第一页」或「第一页是空的」。
3. **没有关键字搜索**：P1 只能当前页过滤，UI 必须写明「仅当前页」，否则用户会以为搜不到就是没有。
4. **没有文件上传**：`grep UploadFile app/` = 0。用户一定会问「能不能传 PDF」，答案写在页面提示里。
5. **删除文档不清理向量**：提示文案必须说明，否则「删了还能检索到」会被当成 bug 报上来。
6. **`react-markdown` 默认不执行 HTML**（安全），不要为了「好看」打开 `rehype-raw`——文档内容是用户输入的。
7. **答案可能很长**：答案卡限高 40vh + 「展开全文」，避免把出处挤出屏幕。
8. **4124 无独立鉴权**：它信任网关注入的 `X-User-Id`，且只绑 `127.0.0.1`。前端**不得**直连 4124。
9. **空集合提问**：`collection_ids` 传了不存在的 id 时后端不报错但检索为空——前端要做「该集合暂无文档」的前置提示。
10. **`status` 枚举与库不一致**：库里有 `processed`（RAG 处理后写入），schema 只认三个值；
    用 PUT 回写该文档时必须省略 `status`，否则 422。前端下拉按库里实际值展示，别只用 schema 枚举。

## 9. 分期与验收

| 期 | 范围 | 后端改动 | 验收（可执行） |
|---|---|---|---|
| **P1 只读** | 三页骨架：检索（问答+出处+查看原文）、文档列表与详情、集合列表 | 无（仅补 vite 代理） | ① `/knowledge/search` 问「怎么重启服务」，答案卡出现且出处指向「重启服务 SOP v3」（该文档是库里唯一有 chunk 的）② 文档列表能按类型/状态筛 ③ 集合列表显示 `ops-sop` 且文档数正确 ④ 20 条路由页面体检不报新错 |
| **P2 写** | 文档新建/编辑/发布/归档/删除、集合新建/编辑/删除 | ① RAG 加 `meta/routes` + 同步脚本多源（或先手工插 11 行）② 文档列表补 `q` 关键字参数 | ① 新建 SOP → 发布 → 检索命中并带出处（端到端一条链）② 非超管用角色授权后能新建，未授权 403 ③ 删除文档后列表消失且提示文案正确 ④ 权限矩阵新增 7 个按钮 + 11 个功能点断言 |
| **P3 增强** | 文件上传（PDF/MD/Word）解析入库、批量导入、切片预览、命中率调试（同一问题对比不同 top_k 的出处） | RAG 加 `/documents/upload`、`/documents/{id}/chunks` | ① 上传一份 PDF → 自动切片 → 检索命中 ② 切片预览与实际 chunk 一致 |

**P1 交付标准**：能给值班人演示「输入问题 → 答案 → 点开原文」这一条链；页面无 console 报错；
不出现「功能占位但点了没反应」。

## 10. 需要你决定的三件事

1. **`/rag` 功能点怎么补**：A 给 RAG 加 `meta/routes`（推荐，与 CICD 一致，长期不漏）；B 先手工插 11 行。→ 选 **A / B**
2. **文档要不要按集合做数据级权限**（像项目那样：某个角色只能看某几个集合）：
   本期不做 / 与 P2 一起做。若做，需要 `role_collections` 表 + 网关再下发一个 scope header。→ 选 **不做 / 一起做**
3. **文件上传进 P2 还是 P3**：进 P2 要多引 PDF 解析（`pymupdf` 等）并处理编码/扫描件；进 P3 则 P2 只能手打文本。→ 选 **P2 / P3**

## 11. 工作量（按本机单会话、含验收）

```
P1  前端 3 页 + API 层 + vite 代理 + 造 2 篇种子文档          ≈ 1 次交付
P2  前端写操作 2 页补全 + RAG meta/routes + 同步脚本 + q 参数  ≈ 1 次交付
P3  上传解析 + 切片预览                                        ≈ 1 次交付（RAG 侧为主）
```

## 12. 留给实现者的判断

- **先造数据再写页面**：库里只有 3 篇同题 SOP、1 个 chunk，列表页与检索页都会被这一条数据锁死；
  动前端前先补 3–5 篇真实内容（含 1 篇 incident 复盘、1 篇 best practice），否则空态与筛选都验不出来。
- **不要把三页做成三个独立模板**：检索页与文档详情共用「Markdown 只读渲染」组件，
  文档编辑与新建共用同一个 Drawer，否则字段一改要改三处。
- **出处要能点**：只显示 `doc_id` 的出处等于没做出处；至少 `title + 片段 + 原文抽屉`。
- 若只有时间做一半，先做「检索 + 文档详情」，把「录入」留到下次——**能查**比**能录**更快产生价值。

---

## 13. 实现结果（2026-11-15）

三条决策按确认执行：**A 多源同步** / **集合级权限要做** / **上传进 P2**。

### 已交付

| 项 | 位置 | 验收 |
|---|---|---|
| 知识库三页（检索/文档/集合） | `ZebraAdmin/src/views/knowledge/*` | 侧边栏有入口；检索问「服务重启的标准步骤」出答案 + 2 条出处 |
| `/rag` vite 代理 | `vite.config.ts` | dev 下 `/rag/collections` 返回 JSON（之前是 index.html） |
| 集合级权限（四层） | RBAC `role_collections` + `/authorization.collections` + 网关 `X-Allowed-Collections` + RAG `scope.py` | tester01 只授集合 1：集合数 1 / 文档 3；读集合 2、读文档 4、按集合 2 检索全部 403 |
| 多源功能点同步 | RAG `GET /api/meta/routes` + `deploy/scripts/sync-functions.py` | 168 条合并，`/rag/*` 13 条入库 |
| 文件上传解析 | RAG `POST /api/documents/upload`（pypdf / python-docx / md / txt） | md 265B → 1 chunk 133 字；docx 37KB → 1 chunk 97 字 |
| 关键字搜索 | `GET /api/documents?q=` | 「灰度」→1 条、「CONCURRENTLY」→1 条、乱码→0 |
| 发布即切片 | `POST /api/documents/{id}/process` | 发布按钮会重建切片；重复调用幂等（先删旧 chunk） |
| 归档即失效 | `PUT documents/{id}` status=archived 时删 chunk | 归档后 chunk 1→0，检索不再命中 |

### 与原设计的偏离（都是为了「说了就得做到」）

1. **状态语义改了**：原设计里 `draft/published/archived` 是业务状态，但 RAG 检索**不看 status 只看 chunks**。
   现在统一为：切片完成 = `processed`（可检索）；归档 = 删切片（真的检索不到）；`published` 仅作业务标记。
2. **上传后状态固定 processed**，不再接受调用方传 status——否则会出现「状态已发布但没切片」的假可检索。
3. **扫描版 PDF 直接报错**：「没有提取到文本（扫描版 PDF 需要先 OCR）」，不落空文档。

### 小马侧（新增，2026-11-15）

三个手工工具已登记进能力管理（`deploy/scripts/init-knowledge-agent-tools.py`，幂等）：

| 工具 | 动作 | 权限 |
|---|---|---|
| `rag_query` | POST /rag/query，问题→答案+出处 | read |
| `rag_documents` | GET /rag/documents，列/搜文档（q、doc_type、collection_id） | read |
| `rag_document_create` | POST /rag/documents，把结论写成文档 | **write，强制 dry_run → 人工审批 → 执行** |

实测：问「知识库里现在都有哪些文档」→ 小马自己调 `rag_documents` 并列出 3 篇（含 doc_id/类型/状态）；
写动作不带 `approval_id` 时只生成审批单（`agent_approval` pending），文档表不变。

注意：写工具建出来的是**未切片**文档，入库后仍需在「文档管理」点发布（或调 `/process`）才可检索。

### P3 补的两个（2026-11-15）

- **切片预览**：`GET /documents/{id}/chunks` + `/{chunk_id}`；前端文档行「切片」→ 抽屉列出每片
  （序号 / 字数 / 是否已向量化 / 预览 / 看全文）。这解决的是最难解释的一类问题——
  「文档明明录了但搜不到」，九成是没切片。
- **ZIP 批量导入**：`POST /documents/upload-zip`，一次最多 50 个 md/txt/pdf/docx，
  逐文件成败独立（坏文件不影响整批），前端逐条展示结果。

### 召回调试（2026-11-15 补完）

原来 `sources` 没有分数，调 top_k 只能凭感觉。现在：

- `retrieval` 拆出 `_search(with_scores=True)`：pgvector `<=>` 是余弦距离，相似度 = 1 − 距离；
  `search_similar_chunks` 改为委派，避免两套逻辑漂移。
- `/rag/query` 的 sources 带 `score`，检索页出处显示「相似度 xx%」。
- 新增 `GET /api/search`：**只检索不生成**，返回命中列表 + 相似度 + 耗时。
  调 top_k、排查漏召回时不必每次烧一次模型。
- 前端检索页拆成两个 tab：`问答` / `召回调试`（相似度进度条、耗时、top_k）。

实测：问「重启服务」→ 命中 1 条 28.0%（stub 词袋 embedding，分数只反映字面重合）。

仍缺：文档版本历史（RAG 侧没有版本表）。

## 14. 接真模型 + 阈值 + 拒答 + 评测基线（2026-11-15 夜）

### 14.1 为什么先做这一步

在此之前 RAG 的 LLM 与 embedding 都指向本地桩（`127.0.0.1:4199`），
embedding 是词袋哈希：链路能证明通，检索质量和答案质量都无法评估。

### 14.2 配置（复用「小马」同款百炼通道）

`deploy/local/stack.env`（Git 忽略）：

```
OPENAI_API_BASE=https://dashscope.aliyuncs.com/compatible-mode/v1   # embedding 用
LLM_API_ENDPOINT=https://dashscope.aliyuncs.com/compatible-mode      # chat 用（客户端自己拼 /v1/chat/completions）
LLM_MODEL=glm-5.2
EMBEDDING_MODEL=text-embedding-v4
EMBEDDING_DIM=1536
OPENAI_API_KEY=<与小马模型 #464 同一把 key>
```

**注意**：`llm_client` 自己拼 `/v1/chat/completions`，所以 `LLM_API_ENDPOINT` 不能带 `/v1`；
`embeddings` 直接拼 `/embeddings`，所以 `OPENAI_API_BASE` 要带 `/v1`。两个变量的格式不一样。

### 14.3 两个必须改的实现缺陷

| 缺陷 | 后果 | 修法 |
|---|---|---|
| embedding 请求不带 `dimensions` | 百炼 v4 默认 1024，写不进 `vector(1536)` 的列 | 新增 `EMBEDDING_DIM`，请求带 `dimensions` |
| embedding 失败时塞零向量兜底 | 检索永远召回不到，但不报错 —— 表现成「文档录进去了搜不到」 | 直接抛 `RuntimeError`，让失败可见 |

### 14.4 阈值与拒答

实测（v4 embedding，语料 6 篇运维文档 + 3 篇重启 SOP）：

| 类型 | 相似度区间 |
|---|---|
| 相关问题 | 0.55 – 0.78 |
| 无关问题 | 0.14 – 0.38 |

默认阈值 `MIN_SCORE=0.45`（`config.py`，可被 `QueryRequest.min_score` 覆盖）。
低于阈值的片段不进上下文；全部低于阈值时**不调模型**，直接返回
`refused=true` + `best_score`，前端显示成黄色警示而不是答案。

同一份 SOP 的 v1/v2/v3 内容几乎相同，按内容 MD5 去重，避免 3 个 top_k 名额被同一段占掉。

### 14.5 评测基线（`deploy/scripts/kb-eval.py`）

语料：新集合 `ops-handbook`（6 篇：数据库变更、发布回滚、Kafka 堆积、Nginx 502、MySQL 主从、Pod OOMKilled）。
用例 18 条：4 精确事实 / 6 同义改写 / 2 跨文档 / 6 负例。

| 配置 | Recall@5 | MRR@5 | 拒答准确率 | 误拒率 | 引用率 |
|---|---|---|---|---|---|
| 桩模型（词袋 embedding） | 无法评估 | — | — | — | — |
| 真 embedding，无阈值 | 100% | 1.000 | **0%** | 0% | 100% |
| 真 embedding，阈值 0.45 | 100% | 1.000 | **100%** | 0% | 100% |
| 真 embedding，阈值 0.50 | 100% | 1.000 | 100% | 0% | 100% |

无阈值时 6 条负例全部被编出答案 —— 这是最危险的失败模式（SRE 会照着幻觉步骤操作）。

### 14.6 仍未做

结构切片（按 Markdown 标题层级）、混合检索（向量 + BM25 + RRF）、rerank、MMR、
流式输出、增量索引、文档版本历史。评测集目前只有 18 条、语料 9 篇，扩到 50 条 / 30 篇后指标才有说服力。

## 15. B 档：结构切片 + 混合检索（2026-11-16）

### 15.1 结构切片（`app/core/rag/chunking.py` 重写）

旧实现先 `re.sub(r'\s+', ' ')` 把全文拍平再按字符窗口切 —— 标题层级、代码块、表格全丢，
一条操作步骤会被从中间切断，YAML 命令被切成两半。

新规则：标题 → 小节 → 段落 → 句子；**代码块与表格是原子单元，绝不切开**；
每块前缀《标题路径》并写进 `chunk_metadata.heading_path`（嵌入时等于带主题标签）；
纯标题小节不产块。

实测 9 篇文档：1 块/篇 → 3 块/篇（按节），代码块与表格完整，`heading_path` 形如
`Pod OOMKilled 处理 > 排查顺序`。

### 15.2 混合检索（`app/core/rag/hybrid.py`）

关键词路用 **pg_trgm**（`CREATE EXTENSION pg_trgm` + GIN 索引），中文取二元组 + 拉丁词条；
RRF（k=60）融合，两路各取 2×top_k 候选。选 trgm 而非 tsvector 的原因：中文全文检索要装
zhparser（镜像变更），trgm 是三字符切片、对中文子串天然有效，PG 官方自带。

**拒答门控与排序分离**（关键设计）：融合后第一名往往是关键词命中块（trigram 0.1~0.3），
拿它比 0.45 阈值会把该答的问题判成拒答。所以：
- 排序：RRF
- 是否「有相关内容」：`max(vector_sim) >= 阈值` 或「命中 ≥2 个查询词条 / 命中长度 ≥8 的标识符」
- 块级保留：向量达标 或 keyword_sim≥0.15 或命中≥2 词条或命中强词条

### 15.3 评测对照（22 用例，min_score=0.45）

| 配置 | Recall@5 | MRR@5 | 拒答准确率 | 误拒率 | 引用率 |
|---|---|---|---|---|---|
| 纯向量 | 100% | 1.000 | 100% | **12.5%** | 75% |
| 混合检索 | 100% | 1.000 | 100% | **0.0%** | 94% |

两条误拒分别是 `CONCURRENTLY 是什么时候用`、`LOGICAL_CLOCK 怎么配`：top5 里已经有正确文档，
但向量分 0.34 / 0.31 低于 0.45。**检索没坏，是阈值判断缺字面证据。**

另有单点证据：`CONCURRENTLY` 单查时，纯向量把「MySQL 主从延迟」排在「数据库变更规范」前面
（0.3467 vs 0.3416），混合检索纠正为数据库变更规范第一（via=both）。

### 15.4 调试能力

`GET /rag/search?...&hybrid=0|1` 支持对照，每条命中返回 `via`（vector/keyword/both）、
`vector_sim`、`keyword_sim`、`rrf_score`、`matched_terms`、`heading_path`。
页面：召回调试表加「命中路径」「标题路径」两列；出处标签显示「关键词命中 / 语义+关键词」
和「位置：文档 > 章节」。

### 15.5 仍然没做

rerank（cross-encoder）、MMR 去冗余、流式输出、文档版本、增量索引；
评测集 22 条 / 语料 9 篇仍偏小，扩到 50 条才能支撑更细的参数比较。

## 16. 扩语料后重测（2026-11-16 收尾）

§15.3 的 22 条用例已经全满分，指标没有区分度（自欺欺人的风险）。把语料扩到 **23 篇 / 64 条用例**：

- `deploy/scripts/kb_corpus.py`：12 篇真实结构文档（多章节 + 表格）+ 2 篇带代码块的
  （K8s 常用排障命令、Git 分支规范），用来验证结构切片不切坏代码块
- 8 条**难负例**：Redis 集群扩容 / ES 冷热分层 / MySQL 分库分表 / K8s 加节点 / Jenkins 装插件 /
  Nginx HTTPS / 告警接钉钉 / PG 逻辑复制 —— 知识库有同主题文档但没写这个内容，
  比「完全无关」更能测出边界
- 拒答判定改看**答案开头 120 字**：模型常先声明「没有关于 X 的资料」再补相邻内容，
  那是正确拒答，不能因为后半段有字就判成编造（原口径把 4 条正确拒答算成了漏拒）

### 16.1 结果（min_score 0.45，64 用例 / 23 篇）

| 配置 | Recall@5 | MRR@5 | 拒答准确率 | 误拒率 | 引用率 |
|---|---|---|---|---|---|
| 纯向量 | 98.0% | 0.913 | 100% | **6.0%** | 94.0% |
| 混合检索 | **100%** | **0.922** | 100% | **0.0%** | **100%** |

纯向量的三处失败都在专有名词与缩写上：

| 问题 | 纯向量表现 | 原因 |
|---|---|---|
| `CONCURRENTLY 是什么时候用` | 首位是 Jenkins 流水线维护，目标排第 2，且被判拒答 | 长标识符在 embedding 里权重极低 |
| `LOGICAL_CLOCK 怎么配` | 目标排第 1 但**被判拒答**（向量分 < 0.45） | 阈值判断缺字面证据 |
| `RTO 是估出来的还是测出来的` | 前 5 条都没有「备份与恢复演练」，且被判拒答 | 三字母缩写几乎没有语义信号 |

混合检索三条全部正确回答。

### 16.2 又两个坑（加权 RRF 那轮之后）

1. **关键词排序必须单列「强词条」档**：含 `circuit_breaking_exception` 的块与一堆含「处理」的块
   `hit_count` 同为 1，再按 trigram 相似度排就掉出 top_k（实测第 13 名开外 → 最终第 5）。
   加一档 `strong_expr` 后升到第 1。
2. **没有强词条时不能造恒假的 `case()`**：`case()` 只接受 `(cond, value)` 元组，
   传单个布尔表达式直接 500 —— 实测「rollout restart 会改镜像吗」这条就 500 了。

### 16.3 仍未做

rerank（cross-encoder）、MMR、流式输出、文档版本、增量索引。
MRR 0.922 说明还有提升空间，主要来自「同主题文档互相抢位」
（大表加索引 → MySQL 慢查询 vs 数据库变更规范；发版回滚 → Git 规范 vs 发布回滚 SOP），
这类需要 rerank 才能分辨。

## 17. rerank（2026-11-16）

融合后仍有 7 条「同主题文档互相抢位」——向量和关键词都给不出高下。接入 **百炼 gte-rerank-v2**
（cross-encoder，同一把 key，非 OpenAI 兼容端点 `/api/v1/services/rerank/text-rerank/text-rerank`）。

设计：融合时多取候选（`min(20, top_k*3)`）再重排，否则 rerank 只能微调；
**任何失败退回融合顺序**（8s 超时），rerank 是增强不是前置条件。

### 17.1 结果（64 用例 / 23 篇，min_score 0.45）

| 配置 | Recall@5 | MRR@5 | 拒答 | 误拒率 | 引用率 |
|---|---|---|---|---|---|
| 混合 + rerank | 100% | **0.967** | 100% | 0.0% | 100% |
| 混合（无 rerank） | 100% | 0.922 | 100% | 0.0% | 100% |

MRR 0.922 → 0.967。6 条排名变化，5 条改善、1 条回退：

| 问题 | 无 rerank | 有 rerank |
|---|---|---|
| 大表加索引要用什么语句？ | 2 | **1** |
| 从库数据比主库慢很多 | 4 | **1** |
| 上游超时和连接被拒分别怎么查 | 2 | **1** |
| Pod 都 Running 但新 Pod Pending 为什么 | 2 | **1** |
| 怎么看一个应用所有副本的日志 | 2 | **1** |
| 大表加索引怎么避免锁表 | 1 | 2（回归，两篇都讲得通） |

### 17.2 两个坑

1. **rerank 必须在组装完 `out` 之后重排**：第一版在 out 之前重排 `fused` 并重建 dict，
   随后的 return 用的是旧 `out` —— 表现是「开了 rerank 但结果一模一样」。
2. **调试表不能默认按相似度排序**：加了 rerank 后最终顺序由重排分决定，
   `defaultSortOrder: 'descend'` 会把后端顺序按相似度又打乱
   （实测 rerank 把「数据库变更规范」排第 1，页面却把 MySQL 排前面）。
   现在按返回顺序展示并加 `#` 序号列。

### 17.3 仍未做

（MMR / 流式 / 文档版本 / 增量索引已在第 18 节完成。）

## 18. 增量索引 · 文档版本 · 流式输出 · MMR（2026-11-16）

四件事一起做，因为都改 `process_document` / `hybrid_search` 这两条主链路；分开改会互相踩。

### 18.1 增量索引：只重嵌变化过的块

**问题**：每次 `process` 都把整篇重切重嵌，23 篇语料点一次全量重建要几十秒 + 几十次嵌入调用。

**做法**：按 `content` 精确匹配复用已有块，只嵌新增/变化的，删掉不在新切片里的。

实测（改一节 4 块的文档）：

```
改一节：共 4 块，复用 3，新嵌入 1，删除 0   ← 只付了 1 次嵌入
回滚后：共 3 块，复用 3，新嵌入 0，删除 1   ← 零嵌入调用
```

边界：`content` 一字不差才算复用。改个错字那一块就要重嵌（这是对的——向量确实变了）。

### 18.2 文档版本：全量快照 + 回滚

新表 `document_versions`（`doc_id + version` 唯一），存标题/正文/类型/状态/标签/集合的全量副本。

| 端点 | 作用 |
|---|---|
| `GET /rag/documents/{id}/versions` | 版本列表（不含正文，列表页不需要几百 KB） |
| `GET /rag/documents/{id}/versions/{n}` | 某版本完整正文 |
| `POST /rag/documents/{id}/versions/{n}/restore` | 回滚（覆盖当前内容 + 重建切片 + 新增一条 restore 快照） |

**必踩的坑**：功能上线前的文档没有历史版本，第一次 PUT 如果只存「改后」状态，
旧内容就永久消失、版本历史等于没有起点。所以首次改动前先补一份 `backfill` 快照。

实测：doc 14 → v1 backfill（381 字）→ v2 update（「正文 381→419 字」）→ 回滚 → 381 字完全一致。

回滚会重建切片（走 18.1 的增量逻辑，切回旧内容时块全部复用，零嵌入）。

### 18.3 流式输出（SSE）

`POST /rag/query/stream`，事件顺序 `sources` → `delta × N` → `done`；拒答只发 `refused` + `done`。
`llm_client.stream_answer` 与 `generate_answer` 用同一套 system prompt ——
引用编号的要求不能两条路径不一样，否则两种调用给出的答案风格会打架。

实测：首个 delta 1.3–3.5 秒（含检索 + rerank + 首 token），总耗时与一次性接口相当。

**前端不能用 axios**：它的浏览器适配不做流式读取，拿不到逐字效果，必须 `fetch` + `ReadableStream`
手工解 SSE。渲染侧引入统一 `view`（一次性结果 或 流式累积），避免写两套分支。

### 18.4 MMR 去冗余：做了，但默认关闭

`mmr_select` 在 rerank 之后做最大边际相关性（用块向量算两两余弦，λ=0.7 偏相关性）。

**最大的坑**：rerank 那一步原来已经截到 `top_k` 了，候选只剩 5 条时 MMR 再怎么去冗余也换不出别的文档——
第一次 A/B 测「文档覆盖数完全没变」，看着像 MMR 没生效，实际是候选池被截断了。
改成 rerank 后保留更宽候选、由 MMR 选出 `top_k`，才真正起作用。

| 指标（64 用例） | MMR 关 | MMR 开 |
|---|---|---|
| Recall@5 | **100%** | 98.0% |
| MRR@5 | **0.967** | 0.957 |
| top5 覆盖文档数（12 问抽样） | 2.42 | **2.75** |
| 拒答 / 误拒 / 引用率 | 100 / 0 / 100% | 100 / 0 / 100% |

回归的具体是「服务发版之后出问题怎么退回上一版？」——MMR 把 `发布回滚 SOP` 的第三块挤掉，
换上 `日志规范与检索`，目标文档直接掉出 top5。

**结论**：检索质量优先，`MMR_ENABLED` 默认 false，需要多样化上下文时按请求传 `mmr=true`。
`mmr` 参数不传 = 走配置；传值 = 覆盖配置（调试页/评测脚本都按这个语义）。

