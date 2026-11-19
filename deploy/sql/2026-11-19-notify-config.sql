-- 发布结果通知（飞书自定义机器人）
--
-- webhook 为空 = 不发送：本地栈默认没有机器人，空值就是「关」，
-- 不要塞一个假地址进去，否则每次发布都刷一条发送失败日志。
INSERT INTO platform_config (key, group_key, label, description, value_type, default_value, value, restart_required)
VALUES
  ('cicd.notify.feishu_webhook', '通知', '飞书机器人 Webhook',
   '发布到终态时推一条消息（成功/失败/取消）。填飞书群自定义机器人的完整 URL；留空 = 不推送',
   'text', '', '', false),
  ('cicd.notify.on_finish', '通知', '发布结束推送',
   '关闭后即使配了 webhook 也不推送（临时静音用）',
   'bool', 'true', 'true', false)
ON CONFLICT (key) DO NOTHING;
