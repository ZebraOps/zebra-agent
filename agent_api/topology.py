"""系统拓扑：静态清单 + 实时健康探测。

为什么清单写在代码里而不是查 Docker/K8s：
拓扑要能解释「谁连谁、走哪个端口」，这是设计事实，不是容器发现结果；
容器名会变、kind 集群会重建，但边缘 → 网关 → 服务的链路是稳定的。
健康状态才是需要实时探测的部分，用短超时并发打一轮，缓存 5 秒。
"""
from __future__ import annotations

import concurrent.futures
import socket
import time
import urllib.error
import urllib.request

CACHE_TTL = 5.0
_cache: dict = {"at": 0.0, "data": None}

# 节点：id / 标题 / 说明 / 列(0-6) / 行 / 类型 / 端口标注
# 类型决定前端配色：ext 外部 / cloud 云 / tunnel 隧道 / edge 入口 / app 应用 /
#                   svc 服务 / data 数据 / dev 开发 / risk 待收口
NODES: list[dict] = [
    {"id": "user",   "title": "用户浏览器", "sub": "zebra.zops.org.cn", "col": 0, "row": 0, "kind": "ext", "bind": "443"},
    {"id": "cf",     "title": "Cloudflare", "sub": "TLS · WAF · Access", "col": 1, "row": 0, "kind": "cloud", "bind": "443"},
    {"id": "tunnel", "title": "cloudflared", "sub": "出站隧道，无入站端口", "col": 2, "row": 0, "kind": "tunnel", "bind": "outbound"},
    {"id": "fw",     "title": "Windows 防火墙", "sub": "三个 profile 关闭", "col": 2, "row": 1, "kind": "risk", "bind": ""},
    {"id": "edge",   "title": "zebra-edge", "sub": "nginx · 静态 + 反代", "col": 3, "row": 0, "kind": "edge", "bind": "127.0.0.1:18080"},
    {"id": "dev",    "title": "Vite dev", "sub": "仅本机开发", "col": 3, "row": 1, "kind": "dev", "bind": "127.0.0.1:4120"},
    {"id": "spa",    "title": "admin 静态包", "sub": "dist · React + antd", "col": 4, "row": 0, "kind": "app", "bind": "静态"},
    {"id": "gw",     "title": "Gateway", "sub": "路由 · 鉴权 · 权限交集", "col": 4, "row": 1, "kind": "app", "bind": "127.0.0.1:4121"},
    {"id": "xiaoma", "title": "小马", "sub": "会话 · 工具编排 · 审计", "col": 4, "row": 2, "kind": "app", "bind": "127.0.0.1:4126"},
    {"id": "api",    "title": "控制面", "sub": "事件 · 审批 · 记忆", "col": 4, "row": 3, "kind": "app", "bind": "127.0.0.1:4125"},
    {"id": "rbac",   "title": "ZebraRBAC", "sub": "用户 · 角色 · 权限", "col": 5, "row": 0, "kind": "svc", "bind": "127.0.0.1:4122"},
    {"id": "cicd",   "title": "ZebraCICD", "sub": "流水线 · K8s 操作", "col": 5, "row": 1, "kind": "svc", "bind": "127.0.0.1:4123"},
    {"id": "rag",    "title": "ZebraRAG", "sub": "入库 · pgvector 检索", "col": 5, "row": 2, "kind": "svc", "bind": "127.0.0.1:4124"},
    {"id": "pg",     "title": "PostgreSQL", "sub": "4 库 + pgvector", "col": 6, "row": 0, "kind": "data", "bind": "127.0.0.1:5432"},
    {"id": "redis",  "title": "Redis", "sub": "队列 · 无密码", "col": 6, "row": 1, "kind": "risk", "bind": "0.0.0.0:6379"},
    {"id": "jenkins", "title": "Jenkins", "sub": "构建执行器", "col": 6, "row": 2, "kind": "data", "bind": "127.0.0.1:9080"},
    {"id": "harbor", "title": "Registry", "sub": "镜像仓库", "col": 6, "row": 3, "kind": "risk", "bind": "0.0.0.0:5000"},
    {"id": "kind",   "title": "kind 集群", "sub": "部署目标", "col": 6, "row": 4, "kind": "data", "bind": "127.0.0.1:8679"},
]

EDGES: list[dict] = [
    {"from": "user", "to": "cf", "label": "HTTPS", "style": "flow"},
    {"from": "cf", "to": "tunnel", "label": "Tunnel", "style": "tunnel"},
    {"from": "tunnel", "to": "edge", "label": "HTTP", "style": "flow"},
    {"from": "edge", "to": "spa", "label": "/*", "style": "flow"},
    {"from": "edge", "to": "gw", "label": "/rbac /cicd", "style": "flow"},
    {"from": "edge", "to": "xiaoma", "label": "/assistant", "style": "flow"},
    {"from": "edge", "to": "api", "label": "/agent/api", "style": "flow"},
    {"from": "gw", "to": "rbac", "label": "鉴权", "style": "flow"},
    {"from": "gw", "to": "cicd", "label": "发布", "style": "flow"},
    {"from": "gw", "to": "rag", "label": "检索", "style": "flow"},
    {"from": "xiaoma", "to": "gw", "label": "MCP 工具", "style": "flow"},
    {"from": "xiaoma", "to": "api", "label": "会话", "style": "flow"},
    {"from": "api", "to": "pg", "label": "agent 表", "style": "flow"},
    {"from": "rbac", "to": "pg", "label": "用户权限", "style": "flow"},
    {"from": "rag", "to": "pg", "label": "向量", "style": "flow"},
    {"from": "cicd", "to": "pg", "label": "任务", "style": "flow"},
    {"from": "cicd", "to": "redis", "label": "队列", "style": "flow"},
    {"from": "cicd", "to": "jenkins", "label": "构建", "style": "flow"},
    {"from": "cicd", "to": "harbor", "label": "镜像", "style": "flow"},
    {"from": "cicd", "to": "kind", "label": "apply", "style": "flow"},
    {"from": "dev", "to": "gw", "label": "本地开发", "style": "dev"},
]

# 探测方式：http 看状态码，tcp 看能否建连。没有条目 = 不做探测（纯展示节点）
PROBES: dict[str, dict] = {
    "edge":    {"type": "http", "url": "http://127.0.0.1:18080/"},
    "dev":     {"type": "http", "url": "http://127.0.0.1:4120/"},
    "gw":      {"type": "http", "url": "http://127.0.0.1:4121/health"},
    "xiaoma":  {"type": "http", "url": "http://127.0.0.1:4126/health"},
    "api":     {"type": "http", "url": "http://127.0.0.1:4125/health"},
    "rbac":    {"type": "http", "url": "http://127.0.0.1:4122/health"},
    "cicd":    {"type": "http", "url": "http://127.0.0.1:4123/health"},
    "rag":     {"type": "http", "url": "http://127.0.0.1:4124/health"},
    "pg":      {"type": "tcp", "host": "127.0.0.1", "port": 5432},
    "redis":   {"type": "tcp", "host": "127.0.0.1", "port": 6379},
    "jenkins": {"type": "http", "url": "http://127.0.0.1:9080/login"},
    "harbor":  {"type": "http", "url": "http://127.0.0.1:5000/v2/"},
    "kind":    {"type": "tcp", "host": "127.0.0.1", "port": 8679},
}


# ---------------- 视图 ----------------
# 按 SeeCode 的规矩：一张图 ≤ 9 个节点、≤ 12 条边，只留一条主路径 + 1 个焦点。
# 18 个节点塞一张读不动，所以拆成两个视图，共用同一份节点定义与健康探测。
FOCAL: dict[str, str] = {"architecture": "gw", "delivery": "cicd"}

VIEWS: dict[str, dict] = {
    "architecture": {
        "title": "网络架构",
        "desc": "公网只穿过一层边缘，服务之间不出本机",
        "caption": "云 → 隧道 → edge → 服务 → 数据；除 Cloudflare 外无任何入站端口暴露",
        "nodes": [
            {"id": "user", "col": 0, "row": 0},
            {"id": "cf", "col": 1, "row": 0},
            {"id": "edge", "col": 2, "row": 0},
            {"id": "gw", "col": 3, "row": 0},
            {"id": "xiaoma", "col": 3, "row": 1},
            {"id": "rbac", "col": 4, "row": 0},
            {"id": "cicd", "col": 4, "row": 1},
            {"id": "rag", "col": 4, "row": 2},
            {"id": "pg", "col": 5, "row": 1},
        ],
        "edges": [
            {"from": "user", "to": "cf", "label": "HTTPS", "kind": "primary"},
            {"from": "cf", "to": "edge", "label": "Tunnel", "kind": "primary"},
            {"from": "edge", "to": "gw", "label": "/rbac", "kind": "primary"},
            {"from": "edge", "to": "xiaoma", "label": "/assistant", "kind": "link"},
            {"from": "gw", "to": "rbac", "label": "鉴权", "kind": "primary"},
            {"from": "gw", "to": "cicd", "label": "发布", "kind": "call"},
            {"from": "gw", "to": "rag", "label": "检索", "kind": "call"},
            {"from": "xiaoma", "to": "gw", "label": "工具调用", "kind": "link"},
            {"from": "rbac", "to": "pg", "label": "用户权限", "kind": "call"},
            {"from": "cicd", "to": "pg", "label": "任务", "kind": "call"},
            {"from": "rag", "to": "pg", "label": "pgvector", "kind": "call"},
        ],
    },
    "delivery": {
        "title": "发布链路",
        "desc": "一次点击之后：排队、构建、推镜像、滚动到集群",
        "caption": "队列把请求与执行解耦；每一步都写回任务状态，失败可从任意阶段重试",
        "nodes": [
            {"id": "edge", "col": 0, "row": 0},
            {"id": "gw", "col": 1, "row": 0},
            {"id": "cicd", "col": 2, "row": 0},
            {"id": "redis", "col": 2, "row": 1},
            {"id": "pg", "col": 2, "row": 2},
            {"id": "jenkins", "col": 3, "row": 0},
            {"id": "harbor", "col": 3, "row": 1},
            {"id": "kind", "col": 4, "row": 0},
        ],
        "edges": [
            {"from": "edge", "to": "gw", "label": "/cicd", "kind": "primary"},
            {"from": "gw", "to": "cicd", "label": "POST /deploy", "kind": "primary"},
            {"from": "cicd", "to": "redis", "label": "入队", "kind": "primary"},
            {"from": "redis", "to": "cicd", "label": "消费", "kind": "async"},
            {"from": "cicd", "to": "jenkins", "label": "触发构建", "kind": "primary"},
            {"from": "jenkins", "to": "harbor", "label": "推镜像", "kind": "primary"},
            {"from": "cicd", "to": "harbor", "label": "校验 tag", "kind": "call"},
            {"from": "cicd", "to": "kind", "label": "apply", "kind": "primary"},
            {"from": "cicd", "to": "pg", "label": "写状态", "kind": "call"},
            {"from": "kind", "to": "harbor", "label": "拉镜像", "kind": "link"},
        ],
    },
}


def _http_ok(url: str, timeout: float = 1.5) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 - 全是本机地址
            return 200 <= r.status < 400, str(r.status)
    except urllib.error.HTTPError as exc:
        # 401/403 说明服务活着，只是要凭证（registry / jenkins）
        return exc.code in (401, 403), str(exc.code)
    except Exception as exc:  # noqa: BLE001
        return False, type(exc).__name__


def _tcp_ok(host: str, port: int, timeout: float = 1.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, "tcp"
    except Exception as exc:  # noqa: BLE001
        return False, type(exc).__name__


def _probe_one(item: tuple[str, dict]) -> tuple[str, dict]:
    node_id, spec = item
    t0 = time.perf_counter()
    if spec["type"] == "http":
        ok, detail = _http_ok(spec["url"])
    else:
        ok, detail = _tcp_ok(spec["host"], spec["port"])
    return node_id, {"state": "ok" if ok else "down", "detail": detail,
                     "ms": int((time.perf_counter() - t0) * 1000)}


def snapshot(force: bool = False) -> dict:
    """返回 {nodes:[...], edges:[...], summary:{...}}；5 秒内复用上一轮探测结果。"""
    now = time.time()
    cached = _cache.get("data")
    if cached and not force and now - _cache["at"] < CACHE_TTL:
        return cached

    health: dict[str, dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for node_id, res in pool.map(_probe_one, PROBES.items()):
            health[node_id] = res

    nodes = []
    for n in NODES:
        h = health.get(n["id"], {"state": "n/a", "detail": "", "ms": 0})
        nodes.append({**n, "state": h["state"], "detail": h["detail"], "ms": h["ms"]})

    ok = sum(1 for n in nodes if n["state"] == "ok")
    down = sum(1 for n in nodes if n["state"] == "down")
    data = {
        "nodes": nodes,
        "edges": EDGES,
        "views": VIEWS,
        "focal": FOCAL,
        "summary": {
            "ok": ok, "down": down,
            "risks": [n["id"] for n in nodes if n["kind"] == "risk"],
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
    }
    _cache.update({"at": now, "data": data})
    return data
