-- 技能使用审计：这次对话到底用了哪个技能、怎么用的
CREATE TABLE IF NOT EXISTS agent_skill_use (
  id bigserial PRIMARY KEY,
  session_id bigint,
  trace_id text DEFAULT '',
  skill_name text NOT NULL,
  how text DEFAULT 'preload',        -- preload（按问题预载）/ tool（模型主动调用）
  actor text DEFAULT '',
  created_at timestamptz DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_skill_use_session ON agent_skill_use(session_id);
