-- 审计回放（平台治理 → 审计回放）的菜单与功能点
--
-- 背景：平台的审计有三层，缺一层就回答不了「当时到底发生了什么」：
--   1. 网关访问日志：请求级（谁调了哪个接口、状态码）——已有；
--   2. CICD 操作审计：业务动作（发布了什么）——已有；
--   3. **AI 调用链时序**：模型想干什么 → 调了哪个工具 → 是否审批 → 验证结果——本页新增。
--
-- 接口在 agent_api（4125），经网关前缀 /agent：
--   GET /api/audit/traces            列表（按 trace 汇总）
--   GET /api/audit/traces/{trace_id} 详情（工具调用 + 审批 + 模型调用）
--
-- 两个坑（和全局日志那次一样）：
--   1. 功能点 uri 必须写**网关实际收到的路径**（/agent/api/audit/*），写成后端本地路径会永远 403；
--   2. 菜单与功能点是两张表，只加一边就会出现「点进去全 403」或「根本找不到入口」。
--
-- 可重复执行。

-- ── 功能点：GET /agent/api/audit/* ─────────────────────────────────────────
INSERT INTO functions (group_id, method_type, uri, func_name, status)
SELECT 1, 'GET', '/agent/api/audit/*', 'agent audit replay read', 0
WHERE NOT EXISTS (SELECT 1 FROM functions WHERE uri = '/agent/api/audit/*');

-- ── 菜单：平台治理 → 审计回放（parent_id 取「平台治理」那一行）──────────────
INSERT INTO menus (menu_name, menu_key, parent_id, order_num, path, icon, status)
SELECT '审计回放', 'governance_audit_replay',
       (SELECT menu_id FROM menus WHERE menu_key = 'governance' LIMIT 1),
       3, '/governance/audit-replay', 'mdi:history', 0
WHERE NOT EXISTS (SELECT 1 FROM menus WHERE menu_key = 'governance_audit_replay');

-- ── 授权：内置管理员角色 ───────────────────────────────────────────────────
INSERT INTO role_functions (role_id, func_id)
SELECT 1, f.func_id FROM functions f
WHERE f.uri = '/agent/api/audit/*'
  AND NOT EXISTS (SELECT 1 FROM role_functions rf WHERE rf.role_id = 1 AND rf.func_id = f.func_id);

INSERT INTO role_menus (role_id, menu_id)
SELECT 1, m.menu_id FROM menus m
WHERE m.menu_key = 'governance_audit_replay'
  AND NOT EXISTS (SELECT 1 FROM role_menus rm WHERE rm.role_id = 1 AND rm.menu_id = m.menu_id);
