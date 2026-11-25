## ZebraRBAC（5 条）

| # | 级别 | 现象 | 位置 | 证据 |
|---|---|---|---|---|
| R1 | ✅ 已修 | 高 | `POST /api/login/refresh-token` **永远 500**，有效令牌也一样 | `app/core/security.py:44` 用了不存在的 `settings.JWT_ALGORITHM` | `AttributeError: 'Settings' object has no attribute 'JWT_ALGORITHM'` |
| R2 | ✅ 已修 | 高 | `GET /api/users/{id}/job` **必 500** | `app/api/v1/endpoints/users.py:300` 访问 `user.job`，模型只有 `user_jobs` | `AttributeError: 'User' object has no attribute 'job'` |
| R3 | ✅ 已修 | 中 | 跨分组创建同名角色 → 500 | API 只校验「分组内唯一」(`roles.py:54`)，但 `roles.role_name` 是全局 unique | `UniqueViolation: duplicate key ... "ix_roles_role_name"` |
| R4 | ✅ 已修 | 中 | 库里存在非数字工号时，创建用户必 500 | `app/crud/user.py:94` 用 `cast(Integer)` 取最大工号 | `InvalidTextRepresentation: invalid input syntax for type integer: "EMP001"` |
| R5 | ✅ 已修 | 低 | 401 丢 `WWW-Authenticate`；422 返回 `{"detail":[...]}`，与全局 `{code,message,data}` 信封不一致 | `main.py:167-180` 自定义异常handler 丢 `exc.headers` | 前端需兼容两种结构 |
