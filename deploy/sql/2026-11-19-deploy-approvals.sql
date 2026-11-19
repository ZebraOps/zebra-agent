-- 生产发布审批：谁发起、谁批、多久失效
--
-- 审批期间任务停 PENDING_APPROVAL 且不入队；超时由后台 sweeper 自动拒绝，
-- 否则任务会永久占住「同应用同环境互斥」，整个环境发不出去。
CREATE TABLE IF NOT EXISTS deploy_approvals (
    id            bigserial PRIMARY KEY,
    task_id       bigint       NOT NULL,
    requested_by  varchar(100) NOT NULL DEFAULT '',
    requested_at  timestamptz  NOT NULL DEFAULT now(),
    expires_at    timestamptz  NOT NULL,
    decided_by    varchar(100) NOT NULL DEFAULT '',
    decided_at    timestamptz  NULL,
    decision      varchar(16)  NOT NULL DEFAULT 'pending',
    reason        varchar(512) NOT NULL DEFAULT ''
);

CREATE UNIQUE INDEX IF NOT EXISTS uk_deploy_approvals_task ON deploy_approvals (task_id);
CREATE INDEX IF NOT EXISTS idx_deploy_approvals_pending ON deploy_approvals (decision, expires_at);
