-- ZebraAgent 审批表（P1）：agent 的写操作必须先落一条 pending，人工批准后才能执行。
-- 设计要点：
--   1. 审批绑定到「具体一次动作」（tool + action + 参数指纹），不能批准一次然后复用
--   2. 状态机 pending → approved/rejected → executed/failed，全程留痕
--   3. 与 agent_tool_call 靠 approval_id 关联，能回答"这条写操作是谁批的"

CREATE TABLE IF NOT EXISTS agent_approval (
    id            bigserial PRIMARY KEY,
    created_at    timestamptz NOT NULL DEFAULT now(),
    tool          text NOT NULL,
    action        text NOT NULL,
    perm          text NOT NULL,
    risk          text NOT NULL,
    args          jsonb NOT NULL,
    args_digest   text NOT NULL,                        -- sha256(canonical args)，防换参数复用审批
    requested_by  text NOT NULL,                        -- agent 身份
    status        text NOT NULL DEFAULT 'pending',
    decided_by    text,
    decided_at    timestamptz,
    executed_at   timestamptz,
    result        jsonb,
    error         text,
    CONSTRAINT agent_approval_status_chk
        CHECK (status IN ('pending', 'approved', 'rejected', 'executed', 'failed')),
    CONSTRAINT agent_approval_risk_chk
        CHECK (risk IN ('write', 'destructive'))
);

CREATE INDEX IF NOT EXISTS idx_approval_status ON agent_approval(status, created_at DESC);

-- 给 agent_tool_call 补一列，便于从审计反查审批
ALTER TABLE agent_tool_call ADD COLUMN IF NOT EXISTS approval_id bigint REFERENCES agent_approval(id);

COMMENT ON TABLE agent_approval IS 'agent 写操作的审批队列：pending 必须人工 approve 后才会执行';

-- 回滚支撑：执行前把对象的原状态存下来，回滚命令据此恢复
ALTER TABLE agent_approval ADD COLUMN IF NOT EXISTS pre_state jsonb;
COMMENT ON COLUMN agent_approval.pre_state IS '执行前的对象快照（用于回滚），由 server 在创建审批单时写入';
