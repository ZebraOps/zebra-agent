-- 发布快照：apply 之前渲染出的整份 YAML
--
-- 现有 changes 是「事后从集群读回来」的实际变化，回答不了
-- 「我们本来要部署什么」。失败任务更是只能看到 changes 为空。
CREATE TABLE IF NOT EXISTS deploy_release_snapshots (
    id          bigserial PRIMARY KEY,
    task_id     bigint      NOT NULL,
    project_id  bigint      NOT NULL DEFAULT 0,
    env_id      bigint      NOT NULL DEFAULT 0,
    content     text        NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uk_release_snapshots_task ON deploy_release_snapshots (task_id);
CREATE INDEX IF NOT EXISTS idx_release_snapshots_app_env ON deploy_release_snapshots (project_id, env_id, task_id DESC);
