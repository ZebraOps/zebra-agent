-- 参数模板的历史快照
--
-- 为什么：参数模板是「一改就影响所有引用它的项目」的对象。把 REPLICAS 从 2 改成 20，
-- 下一个发布会直接起 20 个副本。没有历史就只能靠记忆回滚。
--
-- 写入时机：每次 Update 之前存旧内容；回滚前再把当前内容存一份（restore-point），
-- 保证「滚错了还能再滚回来」。
--
-- 可重复执行。

CREATE TABLE IF NOT EXISTS param_template_histories (
    id          bigserial PRIMARY KEY,
    template_id bigint      NOT NULL,
    version     integer     NOT NULL DEFAULT 1,
    name        varchar(128) NOT NULL DEFAULT '',
    items_json  text        NOT NULL DEFAULT '[]',
    item_count  integer     NOT NULL DEFAULT 0,
    operator    varchar(64) NOT NULL DEFAULT '',
    note        varchar(255) NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_param_tpl_hist
    ON param_template_histories (template_id, id DESC);
