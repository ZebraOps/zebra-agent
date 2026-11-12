-- 小马多用户可用性：一次性的数据/权限修正（2026-11-12）
--
-- 背景：
--   1) 早期 JWT 的 sub 用的是用户名，后来改成用户 id，导致 admin 的 14 条早期会话
--      归属在 user_id='admin'，而当前 sub='1' —— 界面上永远刷不出来（数据在库里）。
--   2) RBAC 里 /__agent_read、/__agent_incident_write 两个权限点只存在于 functions 表，
--      没有挂到任何业务角色上，结果只有超管能用小马，其他角色一律 403 缺少权限点 agent:read。
--
-- 这个脚本可重复执行（幂等）：更新按 user_id 过滤，插入都带 NOT EXISTS。
--
-- 现状（2026-11-12 之后）：
--   ② ③ 两段已经合进 deploy/scripts/init-infra-perms.py + init-infra-role-ui.py，
--   新环境跑那两个脚本即可，不需要再手工执行本文件。
--   保留本文件只为两件事：① 会话归属的数据迁移（脚本不管数据），
--   以及回溯「当时是怎么授权的」。

-- 注意：会话表在 zebra_cicd，权限表在 zebra_rbac，两个库分两段执行
\connect zebra_cicd

BEGIN;

-- ① 把「按用户名存」的会话归并到用户 id
UPDATE agent_session SET user_id = '1' WHERE user_id = 'admin';

COMMIT;

\connect zebra_rbac

BEGIN;

-- ② 补齐权限点（伪 URI：只在权限计算里用，网关不会真的路由到它）
INSERT INTO functions (func_name, method_type, uri, group_id, status)
SELECT v.name, '*', v.uri, 1, '0'
FROM (VALUES
        ('agent:approval:decide',   '/__agent_approval_decide'),
        ('agent:model:write',       '/__agent_model_write'),
        ('agent:capability:write',  '/__agent_capability_write')
     ) AS v(name, uri)
WHERE NOT EXISTS (SELECT 1 FROM functions f WHERE f.uri = v.uri);

-- ③ 挂到业务角色（超管本来就走 all 分支，不需要挂）
--    基础设施只读(2)：只看，能问小马
--    基础设施运维(3)、基础设施高危(4)：看 + 开/推进事件
INSERT INTO role_functions (role_id, func_id, ctime, utime)
SELECT r.role_id, f.func_id, now(), now()
FROM (VALUES (2, '/__agent_read'),
             (3, '/__agent_read'), (3, '/__agent_incident_write'),
             (4, '/__agent_read'), (4, '/__agent_incident_write')
     ) AS r(role_id, uri)
JOIN functions f ON f.uri = r.uri
WHERE NOT EXISTS (
    SELECT 1 FROM role_functions rf WHERE rf.role_id = r.role_id AND rf.func_id = f.func_id
);

-- ④ 让业务角色能看到「智能运维」这一组页面（模型配置/能力管理仍只给超管）
INSERT INTO role_menus (role_id, menu_id, ctime, utime)
SELECT r.role_id, m.menu_id, now(), now()
FROM (VALUES (2, 9), (2, 10), (2, 12),
             (3, 9), (3, 10), (3, 11), (3, 12),
             (4, 9), (4, 10), (4, 11), (4, 12)
     ) AS r(role_id, menu_id)
JOIN menus m ON m.menu_id = r.menu_id
WHERE NOT EXISTS (
    SELECT 1 FROM role_menus rm WHERE rm.role_id = r.role_id AND rm.menu_id = m.menu_id
);

COMMIT;
