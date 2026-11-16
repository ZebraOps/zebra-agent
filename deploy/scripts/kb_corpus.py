"""评测语料（结构与真实运维文档一致：多章节、表格、代码块）。

为什么单独放一个模块而不是散在 kb-eval.py 里：
- 语料会一直扩，混在评测逻辑里改一个错字都要翻半天；
- 用 Markdown 原文写，才能验证「结构切片」到底有没有把代码块/表格切坏。

新增语料：往 DOCS 里加一条 {title, doc_type, content}，跑 `kb-eval.py --seed` 即可（按标题幂等）。
"""

DOCS = [
    {
        "title": "K8s 发布流程与灰度",
        "doc_type": "sop",
        "content": """# K8s 发布流程与灰度

## 适用范围
所有以 Deployment 形式运行的业务服务，包含新增副本、镜像升级、配置变更三类发布。

## 发布前检查
1. 确认目标副本集当前全部就绪：`kubectl get pods -n <ns> -o wide` 中 READY 列与期望副本数一致。
2. 确认镜像已推到 registry 且可拉取（manifest inspect 能返回 200）。
3. 确认本次发布是否包含数据库变更；包含则先按「数据库变更规范」执行迁移并验证回滚脚本。

## 灰度策略
默认按 20% → 50% → 100% 三批推进，每批观察 5 分钟。

| 批次 | 副本比例 | 观察指标 | 通过条件 |
|---|---|---|---|
| 第一批 | 20% | 错误率、P99、就绪数 | 错误率 < 0.5%，P99 不超过基线 1.2 倍 |
| 第二批 | 50% | 同上 + 下游调用错误 | 全部达标 |
| 第三批 | 100% | 同上 | 无新增告警 |

灰度期间不要同时修改 HPA 的 minReplicas，否则副本数变化会让「20%」失去意义。

## 探针要求
- liveness 只做 TCP 或轻量 HTTP，**不要**在里面查数据库；探针超时导致的反复重启比进程僵死更常见。
- readiness 可以查依赖，但超时时间要小于 rollout 的 progressDeadlineSeconds。

## 回滚
发版后 15 分钟内错误率超过 1%，或健康检查连续 3 次失败，立即按「发布回滚 SOP」回滚。
回滚使用上一个成功版本的镜像 tag，不要手工拼 tag。
""",
    },
    {
        "title": "Jenkins 流水线维护",
        "doc_type": "guide",
        "content": """# Jenkins 流水线维护

## 触发方式
平台通过 REST 触发 `POST /job/<name>/buildWithParameters`。

**CSRF 保护开启时必须两件套**：先取 `/crumbIssuer/api/json` 拿到 crumb，并带上同一个会话的
JSESSIONID cookie；只发 crumb 头不带 cookie 会返回 403 No valid crumb。

## 参数与凭据
- 构建参数统一从平台下发的 build_params 读取，脚本里不要写死仓库地址。
- 凭据一律用 Jenkins Credentials 绑定，pipeline 里通过 withCredentials 注入，
  不要用会把值打进构建日志的写法。

## 并发与队列
- 同一个应用同一环境不允许并发构建；用 disableConcurrentBuilds 兜底，平台侧另有互斥。
- 队列积压时先看 executor 数量：`/computer/api/json` 里 idle 为 0 且 queue 持续增长，说明 executor 不足。

## 常见失败
1. Bad substitution：Groovy 单引号字符串里写了变量引用，shell 不插值 —— 改成双引号。
2. Expected a step：双引号里再嵌双引号，Groovy 编译期就报错，提示的行号会误导。
3. 构建成功但镜像没更新：Jenkins job 只在缺失时创建，改了构建模板要先删同名 job 再跑。

## 构建缓存
- Maven/Gradle 缓存挂载到持久卷，清理前先确认没有构建在跑。
- 前端 node_modules 卷在升级 node 大版本后必须清一次，否则原生模块 ABI 不匹配。
""",
    },
    {
        "title": "Prometheus 告警规则维护",
        "doc_type": "guide",
        "content": """# Prometheus 告警规则维护

## 规则分层
| 层级 | 例子 | 通知方式 |
|---|---|---|
| P0 | 核心服务不可用、数据库连接池耗尽 | 电话 + 群 |
| P1 | 错误率超阈值、P99 翻倍 | 群 + 工单 |
| P2 | 磁盘 80%、证书 30 天到期 | 工单 |

## 写规则的三条要求
1. **带 for**：不加 for 的规则会被瞬时抖动触发，至少 5m。
2. **带 severity 与 runbook 标签**：否则值班人拿到告警不知道做什么。
3. **表达式要能自证**：告警文案里带上当前值，例如当前错误率多少，避免只写一句「错误率高」。

## 静默与抑制
- 变更窗口用 Silence，不要直接删规则：删了之后没人记得加回来。
- 抑制规则用「上游故障抑制下游」的方向；反过来会淹没根因。

## 常见误配
- rate 窗口小于抓取间隔：1 分钟窗口在 15s 抓取间隔下只剩 4 个点，抖动极大，用 5 分钟起。
- 用 sum 聚合但忘了按 service 分组：所有服务合成一条曲线，等于没有分服务告警。
""",
    },
    {
        "title": "Redis 内存与淘汰策略",
        "doc_type": "guide",
        "content": """# Redis 内存与淘汰策略

## 容量水位
used_memory 超过 maxmemory 的 80% 就该处理，不要等到淘汰开始。
INFO memory 里同时看 used_memory_rss，两者差距大说明碎片率高（mem_fragmentation_ratio 大于 1.5）。

## 淘汰策略选择
| 场景 | 策略 | 说明 |
|---|---|---|
| 纯缓存 | allkeys-lru | 内存不够时淘汰最久未用 |
| 缓存 + 少量持久数据 | volatile-lru | 只淘汰设了过期时间的 key |
| 队列 / Stream | noeviction | 宁可写入失败，也不丢数据 |

noeviction 下写入失败的错误是「OOM command not allowed when used memory is greater than maxmemory」，
此时应在应用侧降级，而不是调大 maxmemory 掩盖问题。

## 大 key 与热 key
- 大 key：用 --bigkeys 或 MEMORY USAGE 检查，集合类超过 5000 元素、String 超过 10KB 视为大 key。
  大 key 的危害是删除阻塞主线程，4.0+ 用 UNLINK 异步删。
- 热 key：单 key QPS 占整体 20% 以上，考虑本地缓存或拆分成多个 key 打散。

## 慢查询
慢日志看超过 slowlog-log-slower-than 的命令。KEYS、SMEMBERS 大集合、ZRANGE 大范围都是高危命令，
生产环境应禁用 KEYS。
""",
    },
    {
        "title": "Nginx 配置规范",
        "doc_type": "guide",
        "content": """# Nginx 配置规范

## 超时设置
| 配置 | 建议值 | 说明 |
|---|---|---|
| client_header_timeout | 10s | 防止慢速攻击占连接 |
| proxy_connect_timeout | 5s | 连上游的时间 |
| proxy_read_timeout | 60s | 长连接接口单独放大 |
| keepalive_timeout | 65s | 要大于上游的 keepalive 时间 |

## 缓冲与压缩
- proxy_buffering on 时上游响应先落 buffer，慢客户端不会拖住上游；大文件下载要关掉，否则占内存。
- gzip 只对文本开（html、json、css、js），对已压缩的图片/视频开了只是浪费 CPU。

## 日志
- 默认 combined 格式里没有上游耗时，至少要加 upstream_response_time 与 request_time；
  排查「接口慢」时这两个值能立刻区分是上游慢还是客户端慢。
- 日志按天切割用 logrotate 加 USR1 信号，不要 mv 后不管，fd 还指着旧文件，磁盘照样涨。

## 502 的三种成因
1. connect() failed (111: Connection refused)：上游没监听（端口错、进程没起）。
2. upstream prematurely closed connection：上游进程崩溃或被 OOM kill。
3. upstream timed out：上游处理超过 proxy_read_timeout。

三种成因处理方式完全不同，先看 error.log 里的具体措辞再动手。
""",
    },
    {
        "title": "MySQL 慢查询与索引优化",
        "doc_type": "guide",
        "content": """# MySQL 慢查询与索引优化

## 定位
1. 打开慢日志：slow_query_log=ON、long_query_time=1。
2. 用 pt-query-digest 聚合，按总耗时排序而不是按单次耗时 —— 单次很便宜但每秒上千次的查询危害更大。

## 看执行计划
EXPLAIN 重点看四列：

| 列 | 关注点 |
|---|---|
| type | 出现 ALL 是全表扫，index 是全索引扫，都要警惕 |
| key | 实际用了哪个索引；为 NULL 说明没走索引 |
| rows | 预估扫描行数，与实际返回行数差几个数量级说明统计信息过期 |
| Extra | Using filesort、Using temporary 是排序/临时表开销 |

EXPLAIN ANALYZE（8.0.18+）会真正执行并给出实际耗时，比 EXPLAIN 更可信。

## 索引设计
- 联合索引遵循最左前缀；只用到后面几列的查询用不上索引。
- 区分度低的列单独建索引意义不大，放在联合索引末尾更合适。
- 大表加索引要用在线 DDL（ALGORITHM=INPLACE, LOCK=NONE），避免长事务锁表。

## 统计信息
ANALYZE TABLE 在数据量突变（批量导入、大批删除）后必须跑，否则优化器会选错索引。
""",
    },
    {
        "title": "ES 索引与查询性能",
        "doc_type": "guide",
        "content": """# ES 索引与查询性能

## 分片规划
- 单分片建议 10 到 50GB；分片数过多会让每次查询的 overhead 线性增长，过少则无法并行。
- 副本数至少 1；只有 1 个节点时副本无法分配，集群状态会一直是 yellow。

## 写入优化
- 批量写入用 _bulk，单批 5 到 15MB；太小网络往返多，太大容易触发 circuit breaker。
- 需要写入后立即查的场景临时 refresh，不要把 refresh_interval 全局调成 1s。

## 查询优化
1. 能用 filter 就不用 must：filter 不打分、可缓存。
2. 时间范围查询配合索引模板里的时间字段，避免全索引扫描。
3. terms 查询的取值数量超过 1024 会被拒绝（max_terms_count），要拆批。

## 常见异常
- circuit_breaking_exception：堆内存压力大，先看 _nodes/stats/jvm，再考虑降批量或扩堆。
- unassigned_shard：节点掉线或磁盘水位超限（默认 85% 后不再分配分片）。
""",
    },
    {
        "title": "备份与恢复演练",
        "doc_type": "sop",
        "content": """# 备份与恢复演练

## 目标
| 系统 | RPO | RTO | 手段 |
|---|---|---|---|
| PostgreSQL | 15 分钟 | 1 小时 | 每日全量 + WAL 归档 |
| MySQL | 1 小时 | 2 小时 | 每日全量 + binlog |
| 对象存储 | 0 | 4 小时 | 跨区复制 |
| K8s 配置 | 0 | 30 分钟 | 清单入 Git，集群可重建 |

## 备份必须验证的三件事
1. **能解开**：用 pg_restore --list 或 tar -tzf 验证完整性，不做校验的备份等于没有备份。
2. **能恢复**：每季度恢复到一个独立实例做演练，记录实际耗时（RTO 是演练出来的，不是估的）。
3. **数据对得上**：恢复后对比关键表行数与最新一条记录的时间戳。

## 恢复流程（PostgreSQL）
用 pg_restore 带 --clean --if-exists 恢复到独立库，然后查一张关键表的行数确认。

## 演练纪律
- 演练必须在独立的实例和端口上做，不要覆盖生产库。
- 演练结束把结果写进记录：备份大小、恢复耗时、遇到的问题；没有记录的演练等于没做。
""",
    },
    {
        "title": "安全基线与密钥轮换",
        "doc_type": "guide",
        "content": """# 安全基线与密钥轮换

## 口令
- 数据库、Redis、Jenkins、GitLab 的口令不进代码库，只放部署机的环境变量文件。
- 生产口令至少 16 位并包含大小写数字符号；短口令只允许出现在本地开发环境。
- 任何口令都不得出现在构建日志、接口返回、审计记录里；接口只返回掩码尾号。

## 密钥轮换
| 密钥 | 轮换周期 | 影响面 |
|---|---|---|
| 模型 API key | 90 天 | 知识库问答、助手 |
| GitLab PAT | 90 天 | 代码拉取、发布 |
| JWT 密钥 | 180 天 | 所有已登录会话失效，需提前通知 |
| 数据库口令 | 180 天 | 全部服务需同步重启 |

轮换顺序：先让新密钥在服务侧可用 → 切换 → 观察 → 下掉旧密钥。
一次性直接替换会造成「旧 token 全部 401」这类事故。

## 暴露面
- 控制面、数据库、Redis 一律只监听 127.0.0.1 或容器内网，不直接暴露公网。
- 对外只保留一个入口（网关或边缘），其余端口在防火墙层关闭。
- 上线前跑一遍端口清单：任何 0.0.0.0 监听的数据库端口都是高危项。
""",
    },
    {
        "title": "值班手册与故障分级",
        "doc_type": "sop",
        "content": """# 值班手册与故障分级

## 分级标准
| 级别 | 判定 | 响应 | 上报 |
|---|---|---|---|
| P0 | 核心链路不可用，或数据损坏 | 5 分钟 | 立即拉全员，30 分钟未定位升级到技术负责人 |
| P1 | 部分功能不可用、错误率显著上升 | 15 分钟 | 值班群通报，1 小时未恢复升级 |
| P2 | 性能下降、单点异常 | 1 小时 | 工单跟踪 |
| P3 | 咨询、优化建议 | 次工作日 | 无需上报 |

## 处理顺序
1. **先止血再找根因**：能回滚就回滚、能降级就降级，不要在现场做根因分析。
2. 记录时间线：每个动作的时间点写进事件单，事后复盘全靠它。
3. 不要一个人扛：P0/P1 必须有人负责沟通、有人负责操作。

## 交接
交接必须包含：未闭环的事件单号、正在进行的变更、已知隐患（例如某磁盘 85%）、次日计划内的变更窗口。

## 复盘要求
P0/P1 结束后 48 小时内出复盘，包含影响面（用户数/时长）、时间线、根因、改进项与责任人。
改进项必须能验收，写「加强监控」这种不算改进项。
""",
    },
    {
        "title": "容量规划与扩容触发",
        "doc_type": "guide",
        "content": """# 容量规划与扩容触发

## 水位红线
| 资源 | 警戒 | 扩容触发 |
|---|---|---|
| CPU（P95，5 分钟） | 60% | 75% |
| 内存（工作集） | 70% | 85% |
| 磁盘 | 75% | 85% |
| 数据库连接数 | 60% | 80% |

## 扩容判断
- **先看是不是设计问题**：CPU 高但 QPS 不高，往往是单请求计算量大或锁竞争，加机器只是掩盖。
- 应用层扩容优先用 HPA，但 HPA 只在该应用的 request 设置合理时才有效；
  request 太小会导致节点超卖，太大会让扩容排队等节点。
- 数据库扩容先读后写：加只读副本分担查询，再考虑分库分表。

## 容量记录
每次活动前做容量评估：按历史峰值乘 1.5 估算，记录到容量表里。
没有历史数据的系统，先按当前峰值乘 2 预留，活动后按实测收紧。

## 常见误判
- 只看平均值不看 P99：平均 30% 但 P99 已经 90%，扩容前先看长尾。
- 只看 Pod 数不看节点资源：Pod 全 Running 但节点内存已满，新 Pod 会 Pending。
""",
    },
    {
        "title": "日志规范与检索",
        "doc_type": "guide",
        "content": """# 日志规范与检索

## 字段规范
所有服务统一输出 JSON 日志，至少包含：

| 字段 | 说明 |
|---|---|
| ts | ISO8601 带时区 |
| level | debug / info / warn / error |
| service | 服务名 |
| trace_id | 同一次请求的链路 ID，跨服务必须透传 |
| msg | 人读的一句话，不要拼接大量变量 |

## 级别使用
- error：需要人介入的失败（请求失败、依赖不可用）。
- warn：自愈但值得关注的（重试成功、降级生效）。
- info：关键状态变化（启动、配置生效、任务状态迁移）。
- 不要用 info 打请求级明细，一天几十 GB 的访问日志应该走独立的访问日志通道。

## 检索
- 按 trace_id 串起一次请求的所有日志，这是排障最快的方式；没有 trace_id 的日志基本只能靠时间扫。
- 日志里禁止出现完整口令、token、身份证号；确需记录时打码成尾号 4 位。

## 保留期
| 类型 | 保留 |
|---|---|
| 应用日志 | 30 天 |
| 访问日志 | 7 天（需要审计的单独归档） |
| 审计日志 | 1 年 |
""",
    },
    {
        "title": "K8s 常用排障命令",
        "doc_type": "guide",
        "content": """# K8s 常用排障命令

## Pod 起不来
先看状态与事件，不要一上来就看容器日志：

```bash
kubectl get pods -n <ns> -o wide
kubectl describe pod <pod> -n <ns> | tail -30
```

- `ImagePullBackOff`：镜像名/凭据问题，先 `docker manifest inspect` 确认镜像存在。
- `CrashLoopBackOff`：容器起来就退出，看 `kubectl logs <pod> --previous`。
- `Pending`：调度不上，看 events 里的 `Insufficient cpu/memory` 或节点亲和性。

## 看日志
```bash
kubectl logs <pod> -n <ns> --tail=200 -f
kubectl logs <pod> -n <ns> -c <container> --since=10m
```

多副本时用 label 一次拉全部：
```bash
kubectl logs -l app=<name> -n <ns> --tail=50 --prefix=true
```

## 进容器排查
```bash
kubectl exec -it <pod> -n <ns> -- sh
kubectl exec <pod> -n <ns> -- curl -s localhost:3000/healthy
```

## 资源与调度
```bash
kubectl top pod -n <ns> --sort-by=memory
kubectl top node
kubectl describe node <node> | grep -A 5 Allocated
```

## rollout 相关
```bash
kubectl rollout status deployment/<name> -n <ns>
kubectl rollout restart deployment/<name> -n <ns>
kubectl rollout history deployment/<name> -n <ns>
```

`rollout restart` 只是打注解触发重建，不会改镜像；要回滚镜像版本用 `rollout undo --to-revision=N`，
但平台里的回滚口径是「用上一个成功版本的镜像 tag 重新发布」，不要混用两种方式。
""",
    },
    {
        "title": "Git 分支与发布分支规范",
        "doc_type": "sop",
        "content": """# Git 分支与发布分支规范

## 分支模型
| 分支 | 用途 | 生命周期 |
|---|---|---|
| main | 与生产一致，只接受合并 | 长期 |
| develop | 集成分支 | 长期 |
| feature/* | 单个需求或缺陷 | 合并后删除 |
| hotfix/* | 线上紧急修复 | 合回 main 与 develop 后删除 |

## 提交规范
提交信息用 `type(scope): subject` 前缀，type 取 feat / fix / docs / refactor / test / chore。
**一次提交只做一件事**：既改格式又改逻辑的提交，回滚时无法只回滚一半。

## 合并
- 合并前必须 rebase 到最新 develop，避免把别人的提交一起带进去。
- 禁止 `git push --force` 到 main / develop；需要改写历史时用 `--force-with-lease` 且只在自己的分支上。
- 合并用 `--no-ff` 保留合并点，历史上的「这个需求从哪进的主干」才查得到。

## 发布分支与 tag
```bash
git checkout -b release/2026.11.16 develop
git tag -a v1.4.2 -m "release 1.4.2"
git push origin v1.4.2
```

tag 用语义化版本，禁止用日期做 tag 名 —— 无法判断新旧。

## 出问题怎么退
- 未发布的错误提交：`git revert <sha>`（保留历史，可审计）。
- 已发布的版本有问题：走发布回滚（用上一个成功版本的镜像），**不要**在主干上 revert 后再发一版当作回滚，
  那会让「生产到底跑的是哪个提交」变得不可追溯。
- `git reset --hard` 只允许在本地未推送的分支上使用。
""",
    },
]
