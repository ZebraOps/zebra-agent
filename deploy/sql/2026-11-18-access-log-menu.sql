-- 全局日志（网关访问日志）的菜单与功能点
--
-- 背景：平台原来只有 CICD 的业务动作审计（谁发布了什么），没有请求级审计。
-- 网关现在把每次请求落进 gateway_access_log 表（谁、什么时候、哪个接口、状态码、耗时、IP），
-- 查询接口是 GET /admin/logs（列表）、/admin/logs/summary（统计）、/admin/logs/retention（保留策略）。
--
-- 两个坑：
--   1. 功能点缺失不会报错——超管权限全通照样能看，其它角色怎么授权都进不来。
--      所以 uri 必须写成网关实际收到的路径（/admin/logs*），带通配符一次覆盖三个接口。
--   2. 菜单和功能点是两张表：menu 管左侧导航显示，functions 管接口放行。
--      只加菜单不加功能点 = 菜单点进去全是 403；只加功能点不加菜单 = 找不到入口。
--
-- 可重复执行：INSERT ... WHERE NOT EXISTS。

-- ── 功能点：GET /admin/logs* ────────────────────────────────────────────────
INSERT INTO functions (group_id, method_type, uri, func_name, status)
SELECT 1, 'GET', '/admin/logs*', 'gateway logs read', 0
WHERE NOT EXISTS (SELECT 1 FROM functions WHERE uri = '/admin/logs*');

-- ── 菜单：基础设施 → 全局日志 ──────────────────────────────────────────────
-- parent_id = 32 是「基础设施」；order_num = 7 排在节点管理（5）之后
INSERT INTO menus (menu_name, menu_key, parent_id, order_num, path, icon, status)
SELECT '全局日志', 'infra_request_logs', 32, 7, '/infra/logs', 'mdi:format-list-bulleted', 0
WHERE NOT EXISTS (SELECT 1 FROM menus WHERE menu_key = 'infra_request_logs');

-- ── 授权：超管角色本来 all=true，这里给「管理员」角色显式补上 ────────────────
-- role_id = 1 是内置管理员角色。已有则跳过。
INSERT INTO role_functions (role_id, func_id)
SELECT 1, f.func_id FROM functions f
WHERE f.uri = '/admin/logs*'
  AND NOT EXISTS (SELECT 1 FROM role_functions rf WHERE rf.role_id = 1 AND rf.func_id = f.func_id);

INSERT INTO role_menus (role_id, menu_id)
SELECT 1, m.menu_id FROM menus m
WHERE m.menu_key = 'infra_request_logs'
  AND NOT EXISTS (SELECT 1 FROM role_menus rm WHERE rm.role_id = 1 AND rm.menu_id = m.menu_id);
