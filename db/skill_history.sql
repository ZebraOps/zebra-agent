-- 技能历史：每次保存都留一份不可变快照，可回退
CREATE TABLE IF NOT EXISTS agent_skill_history (
  id bigserial PRIMARY KEY,
  name text NOT NULL,
  version text DEFAULT '',
  descr text DEFAULT '',
  body text DEFAULT '',
  hash text DEFAULT '',
  saved_at timestamptz DEFAULT now(),
  saved_by text DEFAULT '',
  action text DEFAULT 'save',          -- create / save / rollback
  note text DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_skill_hist ON agent_skill_history(name, id DESC);
