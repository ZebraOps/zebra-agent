-- 能力管理：MCP 工具注册表 / Skill 注册表 / 绑定
-- 设计：工具与 skill 的**内容**还在各自文件（catalog.yaml、skills/*/SKILL.md），
--       这里只存元数据、启停状态、以及对谁开放。

CREATE TABLE IF NOT EXISTS agent_tool (
  name text PRIMARY KEY,                      -- 工具名（rbac_users / cicd_k8s …）
  service text NOT NULL,
  resource text DEFAULT '',
  risk_max text NOT NULL DEFAULT 'read',      -- read / write / destructive
  action_count int DEFAULT 0,
  actions jsonb DEFAULT '[]'::jsonb,          -- [{id, risk, method, path}]
  enabled boolean DEFAULT true,
  descr text DEFAULT '',
  synced_at timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agent_skill (
  name text PRIMARY KEY,
  version text DEFAULT '',
  descr text DEFAULT '',
  path text NOT NULL,
  hash text DEFAULT '',
  enabled boolean DEFAULT true,
  updated_at timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agent_binding (
  id bigserial PRIMARY KEY,
  created_at timestamptz DEFAULT now(),
  subject text NOT NULL,                      -- user:<sub> / role:<角色名>
  kind text NOT NULL,                         -- tool / skill
  target text NOT NULL,                       -- 工具名 / skill 名
  allowed boolean DEFAULT true,
  note text DEFAULT '',
  UNIQUE (subject, kind, target)
);
