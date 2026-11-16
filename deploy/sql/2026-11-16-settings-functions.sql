-- 平台设置的功能点：/__settings_read 与 /__settings_write
--
-- 为什么需要：agent_api 里 /api/settings 用 require('settings:read' / 'settings:write') 校验，
-- 它查的是 RBAC 的 functions 表。这两行原来不存在，结果是「超管能用（权限全通），
-- 其他角色无论怎么授权都进不来」——功能点缺失不会报错，只会让人以为「权限没生效」。
--
-- 可重复执行：ON CONFLICT 靠 (method_type, uri) 的唯一约束兜底；没有约束时用 WHERE NOT EXISTS。
INSERT INTO functions (group_id, method_type, uri, func_name, status)
SELECT 1, '*', '/__settings_read', 'settings:read', 0
WHERE NOT EXISTS (SELECT 1 FROM functions WHERE uri = '/__settings_read');

INSERT INTO functions (group_id, method_type, uri, func_name, status)
SELECT 1, '*', '/__settings_write', 'settings:write', 0
WHERE NOT EXISTS (SELECT 1 FROM functions WHERE uri = '/__settings_write');
