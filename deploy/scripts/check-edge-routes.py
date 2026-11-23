#!/usr/bin/env python3
"""边缘路由覆盖自检：公网入口（nginx）有没有把每个后端前缀代理出去。

为什么需要这条：本地 dev 有 vite proxy，所以 /alert、/job 在开发机上一切正常；
但公网走 nginx（18080）静态托管 + 反代，**没写 location 的前缀会落进 `location /`
变成 index.html**——页面照常打开，只是数据永远空。2026-11-23 的「SRE 视角没有数据」
就是这个：nginx 里漏了 /alert 和 /job。

判定：网关已知前缀必须各有一条 `location <prefix>.../` 或 `location = <path>`。
"""
from __future__ import annotations

import re
import sys

CONF = "deploy/nginx/default.conf"

# 网关对外暴露的前缀（新增后端服务时这里要加一条）
GATEWAY_PREFIXES = ["/rbac/", "/admin/", "/cicd/", "/rag/", "/route/", "/auth/", "/alert/", "/job/"]

# 直连宿主进程、不经网关的（由 nginx 直接 proxy_pass 到 host.docker.internal）
DIRECT_PREFIXES = ["/assistant/", "/agent/api/"]


def main() -> int:
    try:
        conf = open(CONF, encoding="utf-8").read()
    except OSError as exc:
        print(f"❌ 读不到 {CONF}: {exc}")
        return 2

    locations = set(re.findall(r"location\s+(?:=|\^~|~)?\s*([^\s{]+)\s*\{", conf))

    def covered(prefix: str) -> bool:
        # location /alert/ 或 location /alert 都算覆盖
        return prefix in locations or prefix.rstrip("/") in locations

    missing = [p for p in GATEWAY_PREFIXES + DIRECT_PREFIXES if not covered(p)]

    if missing:
        print(f"❌ 边缘路由缺失 {len(missing)} 个前缀：{' '.join(missing)}")
        print("   表现：公网访问时这些接口落到 location / 返回 index.html，页面打开但数据为空。")
        print(f"   修法：在 {CONF} 里补 location，例如：")
        for p in missing:
            if p in DIRECT_PREFIXES:
                print(f'     location {p} {{ proxy_pass http://host.docker.internal:<端口>; include /etc/nginx/conf.d/proxy_common.conf; }}')
            else:
                print(f'     location {p}  {{ proxy_pass http://$zb_gateway; include /etc/nginx/conf.d/proxy_common.conf; }}')
        return 1

    print(f"✅ 边缘路由覆盖 {len(GATEWAY_PREFIXES) + len(DIRECT_PREFIXES)} 个前缀：{' '.join(GATEWAY_PREFIXES + DIRECT_PREFIXES)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
