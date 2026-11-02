-- 外部服务器默认按只读对待；允许写要显式打开
ALTER TABLE agent_mcp_server ADD COLUMN IF NOT EXISTS read_only boolean DEFAULT true;
