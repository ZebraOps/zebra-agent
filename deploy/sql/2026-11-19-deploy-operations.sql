-- 部署操作流水：重试/回滚/取消/重排这些动作的落库记录
--
-- 为什么需要：这些动作的接口只返回「已提交」，任务状态反映的是「这次发布」的
-- 结果而不是「谁在什么时候点过重试」。没有这张表，验证规则只能断言「接口 200」，
-- 动作被静默丢弃也照样绿。
CREATE TABLE IF NOT EXISTS deploy_operations (
    id          bigserial PRIMARY KEY,
    action      varchar(32)  NOT NULL,
    task_id     bigint       NOT NULL DEFAULT 0,
    batch_id    varchar(64)  NOT NULL DEFAULT '',
    target      varchar(255) NOT NULL DEFAULT '',
    operator    varchar(64)  NOT NULL DEFAULT '',
    status      varchar(16)  NOT NULL DEFAULT 'accepted',
    message     varchar(512) NOT NULL DEFAULT '',
    created_at  timestamptz  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_deploy_operations_task    ON deploy_operations (task_id);
CREATE INDEX IF NOT EXISTS idx_deploy_operations_batch   ON deploy_operations (batch_id);
CREATE INDEX IF NOT EXISTS idx_deploy_operations_action  ON deploy_operations (action);
CREATE INDEX IF NOT EXISTS idx_deploy_operations_operator ON deploy_operations (operator);
