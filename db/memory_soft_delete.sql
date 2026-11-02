-- 记忆改为软删除：删掉的东西仍可查、可恢复
ALTER TABLE agent_memory ADD COLUMN IF NOT EXISTS deleted_at timestamptz;
CREATE INDEX IF NOT EXISTS idx_memory_alive ON agent_memory(user_id, updated_at DESC) WHERE deleted_at IS NULL;
