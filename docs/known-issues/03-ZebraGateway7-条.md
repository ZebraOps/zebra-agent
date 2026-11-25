## ZebraGateway（7 条）

| # | 级别 | 现象 | 位置 | 证据 |
|---|---|---|---|---|
| W1 | ✅ 已修 | 高 | **路由前缀无边界判断**：`/rbac` 会吃掉 `/rbacx/users`，上游收到 `/apix/users` | `internal/router/manager.go:118,166` | `TestServeProxy/前缀无边界匹配` |
| W2 | ✅ 已修 | 中 | `X-Forwarded-Host` 被写成**上游**地址，不是真实 Host | `internal/middleware/proxy.go:63-68`（Director 先改了 `req.Host`） | `TestProxyHandlerForwardsMethodBodyAndHeaders` |
| W3 | ✅ 已修 | 中 | `UpdateRoute` 把任何 DB 错误映射成 404，故障被掩盖 | `internal/handler/route.go:114-117` | 断连时返回「路由不存在」 |
| W4 | ✅ 已修 | 中 | `UpdateRoute` 响应返回**更新前**的旧数据；`Reload()` 错误被吞 | `handler/route.go:136-141` | `Updates(map)` 不回填结构体 |
| W5 | ✅ 已修 | 低 | 删除不存在的记录仍返回 200 success | `handler/route.go:161,307` 不检查 `RowsAffected` | `TestDeleteMissingRowReturnsOK` |
| W6 | ✅ 已修 | 低 | `DiscoverRBACService` 在 client 为 nil 时 panic | `pkg/nacos/config.go:137` | nil pointer dereference |
| W7 | 卫生 | `.gitignore` 的 `cache/` 连带忽略 `pkg/cache/` | `.gitignore:55` | **已修**：改成 `/cache/` |
