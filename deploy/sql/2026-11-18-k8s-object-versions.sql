-- ConfigMap / Secret 的版本快照表（平台侧，用于回滚）
--
-- 为什么平台自己存：k8s 的 ConfigMap/Secret 没有历史版本，改错了只能靠记忆。
-- 每次更新前由 CICD 服务写入一条（含完整内容），回滚时再写一条 restore-point。
--
-- 内容策略：
--   · configmap：data 明文 + binaryData base64；
--   · secret：data 直接 base64（与 k8s 一致），**不额外加密**——否则回滚时无法还原；
--     这张表随平台备份走，属于和 agent_tool_call 同级的审计数据。
--
-- 可重复执行。

CREATE TABLE IF NOT EXISTS k8s_object_versions (
    id          bigserial PRIMARY KEY,
    cluster_id  bigint      NOT NULL,
    kind        varchar(16) NOT NULL,
    namespace   varchar(128) NOT NULL DEFAULT '',
    name        varchar(253) NOT NULL,
    data        text        NOT NULL DEFAULT '{}',
    keys        text        NOT NULL DEFAULT '',
    operator    varchar(64) NOT NULL DEFAULT '',
    action      varchar(16) NOT NULL DEFAULT 'update',
    note        varchar(255) NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_k8s_obj_ver_lookup
    ON k8s_object_versions (cluster_id, kind, namespace, name, id DESC);
