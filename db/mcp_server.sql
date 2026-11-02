-- MCP 服务器注册表（管理外部 MCP 服务器）
CREATE TABLE IF NOT EXISTS agent_mcp_server (
  id bigserial PRIMARY KEY,
  name text UNIQUE NOT NULL,
  transport text NOT NULL DEFAULT 'stdio',   -- stdio | http
  command text DEFAULT '',
  args jsonb DEFAULT '[]'::jsonb,
  url text DEFAULT '',
  env jsonb DEFAULT '{}'::jsonb,
  descr text DEFAULT '',
  enabled boolean DEFAULT true,
  tools jsonb DEFAULT '[]'::jsonb,
  last_status text DEFAULT 'unknown',        -- unknown | ok | error
  last_error text DEFAULT '',
  last_probe_at timestamptz,
  created_at timestamptz DEFAULT now()
);
