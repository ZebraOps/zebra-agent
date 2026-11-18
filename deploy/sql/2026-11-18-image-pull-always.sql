-- 部署模板：imagePullPolicy 从 IfNotPresent 改为 Always
--
-- 为什么：同一个 tag 可以被重复推送覆盖（CI 里很常见），而 IfNotPresent 会让节点
-- 继续用本地旧镜像 —— 现象是「流水线成功、线上还是旧代码」，而且 Pod 状态完全正常，
-- 只能靠 docker images 的创建时间才能发现。
--
-- 代价：每次 Pod 启动都要向 registry 校验一次 manifest（本地 registry 延迟 <5ms）；
-- 想要「拉一次就一直用」的确定性，应该改用 digest 而不是 tag。
--
-- 可重复执行。

UPDATE deployment_templates
SET content = replace(content, 'imagePullPolicy: IfNotPresent', 'imagePullPolicy: Always'),
    updated_at = now()
WHERE content LIKE '%imagePullPolicy: IfNotPresent%';
