ALTER TABLE agent_approval ADD COLUMN IF NOT EXISTS session_id bigint;

-- 回填历史：从 trace 里找同一条 trace 的会话。
--
-- 为什么要加类型守卫：`agent_trace.session_id` 是 **text**（值形如 `mcp-70e0436df36e`，
-- 是外部 harness 的会话键），而 `agent_approval.session_id` 是 **bigint**（指向 agent_session.id）。
-- 两者不是同一套 id 空间，直接 `SET a.session_id = t.session_id` 会报
-- `column "session_id" is of type bigint but expression is of type text` —— 于是这条脚本
-- 在干净库上每次都失败，「审批关联到会话」这个能力从来没真正建起来过。
--
-- 只回填「恰好是纯数字」的那些；其余留空。宁可不关联，也不要塞一个错的 id。
UPDATE agent_approval a SET session_id = t.session_id::bigint
FROM agent_trace t
WHERE a.session_id IS NULL
  AND t.trace_id = a.args->>'trace_id'
  AND t.session_id ~ '^[0-9]+$';
