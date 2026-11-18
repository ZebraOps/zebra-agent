-- 一级菜单「平台治理」：把「全局日志」和「平台设置」收到一起
--
-- 为什么不再挂在「基础设施」下面：基础设施讲的是**被管的对象**（集群、节点、镜像仓库），
-- 而全局日志和平台设置管的是**平台自己**（谁用过、平台怎么配）。混在一起，
-- 新人点「基础设施」会以为进来是一堆服务器，结果看到日志和设置。
--
-- 名字选「平台治理」而不是「系统管理」：
--   - 「系统管理」和已有的「系统架构」（智能运维的子菜单）只差一个字，容易点错；
--   - 这两页的实际职责是审计 + 平台级配置，用「治理」更贴（governance）。
-- 要换名字只改这一行的 menu_name + 前端 locales，别到处找。
--
-- 可重复执行。

-- ── 1. 一级菜单 ──────────────────────────────────────────────────────────
INSERT INTO menus (menu_name, menu_key, parent_id, order_num, path, icon, status)
SELECT '平台治理', 'governance', NULL, 6, '/governance', 'mdi:shield-check-outline', 0
WHERE NOT EXISTS (SELECT 1 FROM menus WHERE menu_key = 'governance');

-- ── 2. 全局日志 + 平台设置 挂到它下面（同时改路径） ─────────────────────────
UPDATE menus SET parent_id = (SELECT menu_id FROM menus WHERE menu_key = 'governance'),
                 path = '/governance/logs', order_num = 1
WHERE menu_key = 'infra_request_logs';

UPDATE menus SET parent_id = (SELECT menu_id FROM menus WHERE menu_key = 'governance'),
                 path = '/governance/settings', order_num = 2
WHERE menu_key = 'settings';

-- ── 3. 授权：原来能看见这两页的角色，现在也得能看见新的一级菜单 ─────────────
-- 只加子菜单不加父菜单，前端菜单树会因为找不到父节点而整棵不显示（大坑）。
INSERT INTO role_menus (role_id, menu_id)
SELECT DISTINCT rm.role_id, m.menu_id
FROM role_menus rm
JOIN menus m ON m.menu_key = 'governance'
WHERE rm.menu_id IN (SELECT menu_id FROM menus WHERE menu_key IN ('infra_request_logs', 'settings'))
  AND NOT EXISTS (
    SELECT 1 FROM role_menus x WHERE x.role_id = rm.role_id AND x.menu_id = m.menu_id
  );
