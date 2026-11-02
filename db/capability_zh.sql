-- 工具的中文说明 + 手动新增工具所需字段
ALTER TABLE agent_tool ADD COLUMN IF NOT EXISTS title_zh text DEFAULT '';
ALTER TABLE agent_tool ADD COLUMN IF NOT EXISTS descr_zh text DEFAULT '';
ALTER TABLE agent_tool ADD COLUMN IF NOT EXISTS source text DEFAULT 'catalog';   -- catalog / manual
ALTER TABLE agent_tool ADD COLUMN IF NOT EXISTS method text;                     -- 仅 manual 用
ALTER TABLE agent_tool ADD COLUMN IF NOT EXISTS gw_path text;                    -- 仅 manual 用
ALTER TABLE agent_tool ADD COLUMN IF NOT EXISTS perm text;                       -- 仅 manual 用
