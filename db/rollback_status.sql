-- 审批单状态新增 rolled_back（回滚后），同步改约束
ALTER TABLE agent_approval DROP CONSTRAINT IF EXISTS agent_approval_status_chk;
ALTER TABLE agent_approval ADD CONSTRAINT agent_approval_status_chk
  CHECK (status = ANY (ARRAY['pending','approved','rejected','executed','failed','rolled_back']));
