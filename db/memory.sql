-- 小马的长期记忆：跨会话记住这个人
CREATE TABLE IF NOT EXISTS agent_memory (
  id bigserial PRIMARY KEY,
  user_id text NOT NULL,                     -- 记住的是"谁"：JWT sub
  kind text NOT NULL DEFAULT 'fact',         -- fact / preference / decision / habit
  content text NOT NULL,                     -- 一句话，越具体越好
  source_session bigint,                     -- 从哪次对话学到的
  source text DEFAULT 'model',               -- model（主动记）/ page（人写的）
  hits int DEFAULT 0,                        -- 被命中注入过几次（用来做衰减/清理）
  created_at timestamptz DEFAULT now(),
  updated_at timestamptz DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_memory_user ON agent_memory(user_id, updated_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_memory_content ON agent_memory(user_id, content);
