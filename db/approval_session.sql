ALTER TABLE agent_approval ADD COLUMN IF NOT EXISTS session_id bigint;
-- 回填历史：从 trace 里找
UPDATE agent_approval a SET session_id = t.session_id
FROM agent_trace t
WHERE a.session_id IS NULL AND t.trace_id = a.args->>'trace_id';
