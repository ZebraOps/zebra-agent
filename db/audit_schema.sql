-- ZebraAgent 审计表（P0-5）
-- 设计原则：一条记录 = 一次 agent 决策的完整链路，能脱离日志系统独立回放。
-- 所有时间用 timestamptz；trace_id 与 OTel trace 对齐，便于跳转 Phoenix。

CREATE TABLE IF NOT EXISTS agent_trace (
    trace_id        text PRIMARY KEY,                 -- OTel trace id
    session_id      text NOT NULL,                    -- 一次对话/一个 incident 的会话
    incident_id     text,                             -- 关联 incident（可空：纯只读问答没有）
    actor_open_id   text NOT NULL,                    -- 发起人（on-behalf-of 的主体）
    agent_identity  text NOT NULL,                    -- agent 以什么身份运行（服务账号）
    goal            text NOT NULL,                    -- 人给的目标（原话，不要改写）
    plan            jsonb,                            -- 计划步骤（含被否掉的备选）
    model           text,                             -- 实际使用的模型（走 LiteLLM 后的名字）
    prompt_version  text,                             -- 提示词版本，便于回归对比
    status          text NOT NULL DEFAULT 'running',  -- running/succeeded/failed/aborted
    started_at      timestamptz NOT NULL DEFAULT now(),
    ended_at        timestamptz,
    CONSTRAINT agent_trace_status_chk CHECK (status IN ('running','succeeded','failed','aborted'))
);

-- 每次工具调用一行。result 存脱敏后的摘要，不存大对象。
CREATE TABLE IF NOT EXISTS agent_tool_call (
    id              bigserial PRIMARY KEY,
    trace_id        text NOT NULL REFERENCES agent_trace(trace_id) ON DELETE CASCADE,
    step_no         int  NOT NULL,
    tool            text NOT NULL,                    -- 语义工具名，如 app.deploy
    perm            text NOT NULL,                    -- 声明的 RBAC 权限点
    risk            text NOT NULL,                    -- read/write/destructive
    args            jsonb NOT NULL,
    dry_run         boolean NOT NULL DEFAULT false,
    approved_by     text,                             -- 审批人；risk!=read 且为空即视为违规
    result          jsonb,
    error           text,
    duration_ms     int,
    verify_status   text,                             -- verified/unverified/failed（写操作必填）
    rollback_of     bigint REFERENCES agent_tool_call(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT agent_tool_call_risk_chk CHECK (risk IN ('read','write','destructive')),
    -- 写/破坏性动作必须有审批人，否则不许入库（宁可失败也不要无审批记录）
    CONSTRAINT agent_tool_call_approval_chk CHECK (risk = 'read' OR approved_by IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_tool_call_trace ON agent_tool_call(trace_id, step_no);
CREATE INDEX IF NOT EXISTS idx_tool_call_tool  ON agent_tool_call(tool, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_trace_actor     ON agent_trace(actor_open_id, started_at DESC);

-- 写操作必须带验证结果：事后审计"agent 说修好了"到底有没有验
CREATE OR REPLACE VIEW v_unverified_writes AS
SELECT trace_id, step_no, tool, risk, created_at
FROM agent_tool_call
WHERE risk <> 'read' AND verify_status IS NULL;

COMMENT ON VIEW v_unverified_writes IS '所有未经 Verify 的写操作：这个视图必须长期为空，否则说明有动作没验证就结束了';
