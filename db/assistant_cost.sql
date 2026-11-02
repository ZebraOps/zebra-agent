-- 精确计费：缓存命中价 + 峰谷计费 + 审计里记命中/未命中 token
ALTER TABLE agent_model ADD COLUMN IF NOT EXISTS cost_cache_in numeric(12,6) DEFAULT 0;   -- 元/1K（缓存命中）
ALTER TABLE agent_model ADD COLUMN IF NOT EXISTS peak_pricing boolean DEFAULT false;      -- true = 存的单价是高峰价，空闲时段打对折

ALTER TABLE agent_llm_call ADD COLUMN IF NOT EXISTS cache_hit_tokens int DEFAULT 0;
ALTER TABLE agent_llm_call ADD COLUMN IF NOT EXISTS cache_miss_tokens int DEFAULT 0;
