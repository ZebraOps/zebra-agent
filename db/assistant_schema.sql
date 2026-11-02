-- 小马（平台内置助手）数据表：模型配置 / 模型调用审计 / 会话 / 消息
-- 库：zebra_cicd（与既有审计表同库）

CREATE TABLE IF NOT EXISTS agent_model (
  id bigserial PRIMARY KEY,
  provider text NOT NULL,                     -- deepseek / qwen / ollama / lkeap
  model text NOT NULL,
  base_url text NOT NULL,
  key_cipher text,                            -- Fernet 密文，可为空（本地 ollama）
  cost_in numeric(12,6) DEFAULT 0,            -- 元 / 1K prompt tokens
  cost_out numeric(12,6) DEFAULT 0,
  max_tokens int DEFAULT 2048,
  enabled boolean DEFAULT true,
  is_default boolean DEFAULT false,
  created_at timestamptz DEFAULT now(),
  UNIQUE (provider, model)
);

CREATE TABLE IF NOT EXISTS agent_llm_call (
  id bigserial PRIMARY KEY,
  created_at timestamptz DEFAULT now(),
  trace_id text NOT NULL,
  session_id bigint,
  model_id bigint,
  model text NOT NULL,
  prompt_tokens int DEFAULT 0,
  completion_tokens int DEFAULT 0,
  cost numeric(12,6) DEFAULT 0,
  latency_ms int DEFAULT 0,
  status text NOT NULL DEFAULT 'ok',          -- ok / error
  error text
);

CREATE TABLE IF NOT EXISTS agent_session (
  id bigserial PRIMARY KEY,
  created_at timestamptz DEFAULT now(),
  user_id text NOT NULL,
  title text DEFAULT '',
  page_ctx jsonb,
  model text DEFAULT ''
);

CREATE TABLE IF NOT EXISTS agent_message (
  id bigserial PRIMARY KEY,
  created_at timestamptz DEFAULT now(),
  session_id bigint NOT NULL REFERENCES agent_session(id) ON DELETE CASCADE,
  role text NOT NULL,                         -- user / assistant / tool
  content text DEFAULT '',
  tool_calls jsonb,
  tokens int DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_msg_session ON agent_message(session_id, id);
CREATE INDEX IF NOT EXISTS idx_llm_trace ON agent_llm_call(trace_id);
