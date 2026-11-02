-- 写操作两阶段记账：先 in-flight，再补结果。中断也能看见「可能已生效」的写。
ALTER TABLE agent_tool_call ADD COLUMN IF NOT EXISTS exec_state text DEFAULT 'done';
ALTER TABLE agent_tool_call ADD COLUMN IF NOT EXISTS finished_at timestamptz;
UPDATE agent_tool_call SET exec_state = 'done' WHERE exec_state IS NULL;

CREATE OR REPLACE VIEW v_orphan_writes AS
SELECT id, created_at, tool, args->>'action' AS action, approval_id, approved_by,
       now() - created_at AS age
FROM agent_tool_call
WHERE exec_state = 'inflight'
ORDER BY id DESC;
