ALTER TABLE agent_approval ADD COLUMN IF NOT EXISTS rolled_back_at timestamptz;
ALTER TABLE agent_approval ADD COLUMN IF NOT EXISTS rollback_result jsonb;
ALTER TABLE agent_approval ADD COLUMN IF NOT EXISTS rollback_error text;
