-- 事件搜索的索引：ILIKE '%关键词%' 默认全表扫，pg_trgm 让它走 GIN 索引
-- 应用方式：docker exec -i zebra-pg psql -U zebra -d zebra_cicd < db/incident_search_index.sql

CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 标题模糊匹配
CREATE INDEX IF NOT EXISTS idx_incident_title_trgm
    ON agent_incident USING gin (title gin_trgm_ops);

-- 症状模糊匹配（COALESCE(symptom,'') 在查询里，这里对原列建索引即可）
CREATE INDEX IF NOT EXISTS idx_incident_symptom_trgm
    ON agent_incident USING gin (symptom gin_trgm_ops);

-- 时间范围 + 排序：复盘常用「某天到某天，按时间排」
CREATE INDEX IF NOT EXISTS idx_incident_created_at
    ON agent_incident (created_at DESC);

-- 操作人筛选
CREATE INDEX IF NOT EXISTS idx_incident_actor
    ON agent_incident (actor);
