-- ZebraAgent incident（P2）：一次故障处理是一个有状态的对象，不是一个聊天窗口。
--
-- 状态机：
--   observe → hypothesize → plan → awaiting_approval → acting → verifying → closed
--   任意状态可 → aborted（人主动放弃）
--   verifying 失败 → 退回 plan（重新给方案），不允许直接 closed
--
-- 设计原则：状态迁移必须留痕（agent_incident_event），且"进入某状态"有前置字段要求，
-- 缺字段就不许迁移——避免出现"计划都没写就进入待审批"这种假流程。

CREATE TABLE IF NOT EXISTS agent_incident (
    id            bigserial PRIMARY KEY,
    trace_id      text,
    title         text NOT NULL,
    severity      text NOT NULL DEFAULT 'medium',
    state         text NOT NULL DEFAULT 'observe',
    actor         text NOT NULL,
    symptom       text,                          -- observe 阶段：看到了什么
    hypothesis    text,                          -- hypothesize 阶段：判断是什么原因
    plan          jsonb,                         -- plan 阶段：步骤 / 期望效果 / 回滚方案
    approval_id   bigint REFERENCES agent_approval(id),
    tool_call_ids bigint[],                      -- acting 阶段：实际执行了哪些调用
    verify_result jsonb,                         -- verifying 阶段：验证结论
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    closed_at     timestamptz,
    CONSTRAINT agent_incident_state_chk CHECK (state IN
        ('observe','hypothesize','plan','awaiting_approval','acting','verifying','closed','aborted')),
    CONSTRAINT agent_incident_severity_chk CHECK (severity IN ('low','medium','high','critical'))
);

CREATE TABLE IF NOT EXISTS agent_incident_event (
    id          bigserial PRIMARY KEY,
    incident_id bigint NOT NULL REFERENCES agent_incident(id) ON DELETE CASCADE,
    ts          timestamptz NOT NULL DEFAULT now(),
    from_state  text,
    to_state    text NOT NULL,
    actor       text NOT NULL,
    note        text,
    payload     jsonb
);

CREATE INDEX IF NOT EXISTS idx_incident_state ON agent_incident(state, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_incident_event ON agent_incident_event(incident_id, ts);

-- 回放用视图：一条 incident 的完整时间线
CREATE OR REPLACE VIEW v_incident_timeline AS
SELECT i.id AS incident_id, i.title, i.severity, i.state AS current_state,
       e.ts, e.from_state, e.to_state, e.actor, e.note
FROM agent_incident i
JOIN agent_incident_event e ON e.incident_id = i.id
ORDER BY i.id, e.ts;
