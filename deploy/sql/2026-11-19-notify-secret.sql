-- 飞书机器人签名校验密钥
--
-- 机器人开了「签名校验」就必须带 timestamp + sign，否则飞书拒收（HTTP 200 + code 19021）。
-- 留空 = 没开签名校验，请求不带签名字段。
INSERT INTO platform_config (key, group_key, label, description, value_type, default_value, value, secret)
VALUES ('cicd.notify.feishu_secret', '通知', '飞书签名密钥',
        '机器人若开启了「签名校验」，把密钥填这里；留空表示未开启', 'text', '', '', true)
ON CONFLICT (key) DO NOTHING;
