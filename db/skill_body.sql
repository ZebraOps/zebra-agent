-- 技能正文入库：DB 成为唯一事实来源，文件只做一次性导入
ALTER TABLE agent_skill ADD COLUMN IF NOT EXISTS body text DEFAULT '';
ALTER TABLE agent_skill ALTER COLUMN path DROP NOT NULL;
