-- 平台全局配置中心（P1）
-- 库：zebra_cicd（沿用 agent_api 现有的库，服务侧用 HTTP /internal/settings/effective 拉取，不跨库）
-- 可重复执行。

CREATE TABLE IF NOT EXISTS platform_config (
  key           text PRIMARY KEY,
  group_key     text        NOT NULL,
  label         text        NOT NULL,
  value         text,
  default_value text,
  value_type    text        NOT NULL DEFAULT 'text',
  choices       jsonb,
  secret        boolean     NOT NULL DEFAULT false,
  description   text,
  updated_by    text,
  updated_at    timestamptz
);

-- 每次写入 +1：页面用它证明「服务真的拉到了新值」，而不是写库成功就报成功
CREATE TABLE IF NOT EXISTS platform_config_state (
  id         int PRIMARY KEY DEFAULT 1,
  version    bigint      NOT NULL DEFAULT 1,
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT platform_config_state_single CHECK (id = 1)
);
INSERT INTO platform_config_state (id, version) VALUES (1, 1) ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS platform_config_audit (
  id         bigserial PRIMARY KEY,
  key        text        NOT NULL,
  old_value  text,
  new_value  text,
  masked     boolean     NOT NULL DEFAULT false,
  actor      text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_pca_key_time ON platform_config_audit (key, created_at DESC);

-- ── 种子：只补默认值，不覆盖已经存在的行（value 保持 NULL = 用默认值）──
INSERT INTO platform_config (key, group_key, label, value, default_value, value_type, secret, description) VALUES
  ('rag.llm.endpoint', '模型与向量', '对话接口地址', NULL, 'https://dashscope.aliyuncs.com/compatible-mode', 'text', false,
   '对话模型的基础地址。注意不要带 /v1 —— 客户端自己拼 /v1/chat/completions。'),
  ('rag.llm.model', '模型与向量', '对话模型', NULL, 'glm-5.2', 'text', false,
   '生成答案用的模型名，需与接口地址同一家。'),
  ('rag.llm.api_key', '模型与向量', '模型 key', NULL, NULL, 'secret', true,
   '对话与向量共用一把 key。写入后只显示尾号，任何接口都不回明文。'),
  ('rag.embedding.api_base', '模型与向量', '向量接口地址', NULL, 'https://dashscope.aliyuncs.com/compatible-mode/v1', 'text', false,
   '向量接口地址。这里必须带 /v1 —— 客户端拼的是 {base}/embeddings。与对话地址格式不同，别抄错。'),
  ('rag.embedding.model', '模型与向量', '向量模型', NULL, 'text-embedding-v4', 'text', false,
   '换向量模型等于换向量空间，必须重建全部切片，否则新旧向量无法比较。'),
  ('rag.embedding.dim', '模型与向量', '向量维度', NULL, '1536', 'int', false,
   '必须与数据库 chunks.embedding 的 vector(N) 一致。百炼 v4 默认 1024，所以要显式传。'),

  ('rag.rerank.model', '模型与向量', '重排模型', NULL, 'gte-rerank-v2', 'string', false,
   '粗排后的精排模型（cross-encoder）。失败自动退回融合顺序，所以换错了不会报错、只会变差——换完必须跑评测。'),

  ('rag.rerank.enabled', '检索与答案', '启用重排', NULL, 'true', 'bool', false,
   '关闭后只走 RRF 融合顺序（MRR 0.967 → 0.922）。排障时可临时关掉以区分「召回问题」和「排序问题」。'),

  ('rag.min_score', '检索与答案', '相似度阈值', NULL, '0.45', 'float', false,
   '低于该相似度的片段不进上下文；全部低于阈值时直接拒答，不调用模型。'),
  ('rag.top_k', '检索与答案', '默认召回条数', NULL, '10', 'int', false,
   '一次检索取多少个片段。'),
  ('rag.llm.temperature', '检索与答案', '温度', NULL, '0.7', 'float', false,
   '越低越稳定。运维问答建议 0.2~0.4。'),
  ('rag.llm.max_tokens', '检索与答案', '最大回答长度', NULL, '2000', 'int', false,
   '答案的 token 上限，2000 约等于 1200 个汉字。'),

  ('rag.chunk_size', '入库与切片', '切片大小（字符）', NULL, '500', 'int', false,
   '集合没有单独配置时用这个值。'),
  ('rag.chunk_overlap', '入库与切片', '切片重叠（字符）', NULL, '50', 'int', false,
   '相邻切片的重叠长度，避免一句话被切断丢上下文。'),
  ('rag.upload.max_mb', '入库与切片', '单文件上限（MB）', NULL, '20', 'int', false,
   '上传单个文件的大小上限。'),
  ('rag.upload.max_zip_entries', '入库与切片', 'ZIP 单次文件数', NULL, '50', 'int', false,
   '批量导入时一个压缩包最多处理多少个文件，防止一次把向量接口打爆。'),

  ('rag.version_keep', '入库与切片', '文档版本保留个数', NULL, '20', 'int', false,
   '每个文档只保留最近 N 个全量快照。0 = 不裁剪——长期高频改动的文档会让表与备份无限增长。允许范围 5–500。'),
  ('rag.rate_limit.query_per_min', '检索与答案', '每用户每分钟问答次数', NULL, '30', 'int', false,
   '防手滑：一次问答要花一次 embedding + rerank + 生成，写错的循环能在几分钟内烧光额度。0 = 不限制。'),
  ('rag.rate_limit.ingest_per_hour', '入库与切片', '每用户每小时入库次数', NULL, '60', 'int', false,
   '一次入库可能触发多次 embedding 调用，这里按小时限次数。0 = 不限制。'),

  ('feature.rag.enabled', '功能开关', '启用知识库', NULL, 'true', 'bool', false,
   '关闭后知识库的检索与上传禁用，已入库文档仍可浏览。'),
  ('feature.agent.write_enabled', '功能开关', '允许助手执行写操作', NULL, 'true', 'bool', false,
   '关闭后小马只能读，所有写操作直接拒绝（审批流程仍保留）。'),
  ('feature.agent.daily_budget_yuan', '模型与向量', 'AI 每日费用预算（元）', NULL, '50', 'float', false,
   '统计小马对话与知识库 RAG（含流式问答）当日总费用；超过阈值自动向告警中心发送 ModelBudgetExceeded 告警，0 表示不限。'),
  ('feature.agent.monthly_budget_yuan', '模型与向量', 'AI 每月费用预算（元）', NULL, '500', 'float', false,
   '统计小马与知识库当月总费用预算；0 表示不限。'),
  ('feature.agent.budget_exceed_readonly', '功能开关', '超预算自动熔断为只读并降级', NULL, 'true', 'bool', false,
   '开启后，一旦当日或当月费用达到预算阈值，小马自动切回只读模式并优先使用备选低成本模型。'),
  ('feature.deploy.auto_rollback_default', '功能开关', '新建部署默认自动回滚', NULL, 'false', 'bool', false,
   '只影响新建的应用×环境配置的默认值，不改动已有配置。')
ON CONFLICT (key) DO NOTHING;

-- ── P1.1（2026-11-16）：restart_required + CICD/RBAC 的具体项 ──
-- restart_required=true 的项改了必须重启服务才生效：页面要标「需重启」，
-- 否则用户会以为「保存成功=已生效」（已有 /health 的 config_version 作为佐证）。
ALTER TABLE platform_config ADD COLUMN IF NOT EXISTS restart_required boolean NOT NULL DEFAULT false;

INSERT INTO platform_config (key, group_key, label, value, default_value, value_type, secret, description, restart_required) VALUES
  ('cicd.deploy.watch_window_minutes', '发布策略', '发布后观察窗时长（分钟）', NULL, '10', 'int', false,
   '发布任务成功后盯防同服务未静默 P0/P1 告警的观察期时长；设为 0 关闭观察窗守卫。', false),
  ('cicd.deploy.watch_auto_approval', '发布策略', '观察期告警自动建回滚审批单', NULL, 'true', 'bool', false,
   '观察窗内捕获同服务 P0/P1 告警时，自动关联上一成功版本快照拉起人工回滚审批单（仍须人工批准才执行）。', false),
  ('cicd.deploy.max_batch_size', '发布策略', '批量发布上限（个应用）', NULL, '20', 'int', false,
   '一次批量发布最多包含多少个应用。超过直接拒绝并提示拆批——串行执行时大批次会长时间占住队列。', false),
  ('cicd.task.stale_timeout_minutes', '发布策略', '僵死任务判定（分钟）', NULL, '40', 'int', false,
   '非终态任务超过这个时间没有推进，就被标记为失败（worker 重启/崩溃留下的僵尸）。必须大于单个任务最长构建时间。', false),
  ('cicd.approval.timeout_minutes', '发布策略', '生产审批有效期（分钟）', NULL, '30', 'int', false,
   '生产环境发布需要另一个人批准；超过这个时间未处理则自动拒绝（任务落为已取消，可重新发起）。', false),
  ('cicd.notify.feishu_webhook', '通知', '飞书机器人 Webhook', NULL, '', 'text', false,
   '发布到终态（成功/失败/取消）时推一条消息。填飞书群自定义机器人的完整 URL；留空 = 不推送。', false),
  ('cicd.notify.feishu_secret', '通知', '飞书签名密钥', NULL, '', 'text', true,
   '机器人若开启了「签名校验」，把密钥填这里；留空表示未开启。签名错时飞书返回 HTTP 200 + code 19021，页面「测试通知」能当场暴露。', false),
  ('cicd.notify.on_finish', '通知', '发布结束推送', NULL, 'true', 'bool', false,
   '关闭后即使配了 webhook 也不推送（临时静音用）。', false),
  ('rbac.password.min_length', '权限与会话', '密码最短长度', NULL, '6', 'int', false,
   '新建用户、改密码时的最小长度。改小会让弱口令通过，改大后已有用户不受影响。', false),
  ('rbac.access_token_expire_minutes', '权限与会话', '登录有效期（分钟）', NULL, '11520', 'int', false,
   '签发的 token 有效期，默认 11520 分钟（8 天）。只影响之后新登录的 token，已签发的不变。', false)
ON CONFLICT (key) DO NOTHING;
