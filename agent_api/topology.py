"""系统与业务服务拓扑：平台静态骨架 + 本地业务服务动态发现 + 实时健康探测。

两层拓扑合一：
1. 平台骨架（本地全栈 / 网络架构 / 发布链路）：覆盖网关、RBAC、CICD、RAG、控制面、小马、
   ZebraAlert、ZebraJob、PostgreSQL（自动读取实际 PG_PORT，本机 15432）、Redis、模型桩及本地监控栈。
2. 业务服务拓扑（business）：动态聚合三类真实被管业务对象并叠加未恢复告警与近 6h 发布变更：
   - ZebraCICD 已登记应用 + 活跃 K8s 集群（如 kind-zebra）实时工作负载副本状态
   - ZebraAlert 启用的业务探针目标（probe_targets，实时探测 TCP/HTTP）
   - ZebraGateway 动态挂载的非平台自定义业务路由（service_routes）
"""
from __future__ import annotations

import ast
import concurrent.futures
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import psycopg2

CACHE_TTL = 5.0
_cache: dict[str, Any] = {"at": 0.0, "data": None}

BUILTIN_GW_PREFIXES = {"/rbac", "/cicd", "/rag", "/alert", "/job", "/agent", "/assistant"}
SYSTEM_K8S_NAMESPACES = {"kube-system", "kube-public", "kube-node-lease", "local-path-storage"}


def _pg_host_port() -> tuple[str, int]:
    host = os.environ.get("PG_SERVER") or os.environ.get("PG_HOST") or "127.0.0.1"
    port_str = os.environ.get("PG_PORT") or ""
    if ":" in host:
        host, _, embedded = host.rpartition(":")
        port_str = port_str or embedded
    if port_str.isdigit():
        return host, int(port_str)
    # 本机开发栈默认映射在 15432；若未注入环境变量则优先探测 15432
    for candidate in (15432, 5432):
        try:
            with socket.create_connection((host, candidate), timeout=0.3):
                return host, candidate
        except OSError:
            continue
    return host, 15432


def _pg_conn(dbname: str):
    host, port = _pg_host_port()
    user = os.environ.get("PG_USER", "zebra")
    pw = os.environ.get("PG_PASSWORD", "local-dev-only-2026")
    return psycopg2.connect(
        host=host,
        port=port,
        dbname=dbname,
        user=user,
        password=pw,
        connect_timeout=2,
    )


def _base_nodes(pg_host: str, pg_port: int) -> list[dict[str, Any]]:
    return [
        {"id": "user",    "title": "用户浏览器",      "sub": "控制台与公网访问",       "kind": "ext",    "bind": "443 / 本机"},
        {"id": "cf",      "title": "Cloudflare",     "sub": "TLS · WAF · Access",   "kind": "cloud",  "bind": "443"},
        {"id": "tunnel",  "title": "cloudflared",    "sub": "出站隧道，无入站端口",   "kind": "tunnel", "bind": "outbound"},
        {"id": "fw",      "title": "Windows 防火墙", "sub": "主机边界策略",          "kind": "risk",   "bind": ""},
        {"id": "edge",    "title": "zebra-edge",     "sub": "nginx · 静态 + 反代",   "kind": "edge",   "bind": "127.0.0.1:18080"},
        {"id": "dev",     "title": "ZebraAdmin",     "sub": "管理控制台 · Vite",     "kind": "dev",    "bind": "127.0.0.1:4120"},
        {"id": "web",     "title": "ZebraWeb",       "sub": "官网与文档 · Vite",     "kind": "dev",    "bind": "127.0.0.1:5173"},
        {"id": "spa",     "title": "admin 静态包",   "sub": "dist · React + antd",   "kind": "app",    "bind": "静态"},
        {"id": "gw",      "title": "Gateway",        "sub": "路由 · JWT · 权限交集", "kind": "app",    "bind": "127.0.0.1:4121"},
        {"id": "xiaoma",  "title": "小马助手",       "sub": "会话 · 工具编排 · 审计", "kind": "app",    "bind": "127.0.0.1:4126"},
        {"id": "api",     "title": "AI 控制面",      "sub": "事件 · 审批 · 回放",    "kind": "app",    "bind": "127.0.0.1:4125"},
        {"id": "rbac",    "title": "ZebraRBAC",      "sub": "组织 · 角色 · 权限",    "kind": "svc",    "bind": "127.0.0.1:4122"},
        {"id": "cicd",    "title": "ZebraCICD",      "sub": "发布 · K8s · 主机",     "kind": "svc",    "bind": "127.0.0.1:4123"},
        {"id": "rag",     "title": "ZebraRAG",       "sub": "知识库 · 混合检索",     "kind": "svc",    "bind": "127.0.0.1:4124"},
        {"id": "alert",   "title": "ZebraAlert",     "sub": "告警归一 · 降噪 · 值班", "kind": "svc",    "bind": "127.0.0.1:4127"},
        {"id": "job",     "title": "ZebraJob",       "sub": "编排调度 · 多签审批",   "kind": "svc",    "bind": "127.0.0.1:4128"},
        {"id": "pg",      "title": "PostgreSQL",     "sub": "6 业务库 + pgvector",   "kind": "data",   "bind": f"{pg_host}:{pg_port}"},
        {"id": "redis",   "title": "Redis",          "sub": "异步发布队列",          "kind": "data",   "bind": "127.0.0.1:6379"},
        {"id": "stub",    "title": "StubModel",      "sub": "本地模型与向量桩",      "kind": "dev",    "bind": "127.0.0.1:4199"},
        {"id": "jenkins", "title": "Jenkins",        "sub": "构建执行器",            "kind": "data",   "bind": "127.0.0.1:9080"},
        {"id": "harbor",  "title": "Registry",       "sub": "容器镜像仓库",          "kind": "risk",   "bind": "0.0.0.0:5000"},
        {"id": "kind",    "title": "kind-zebra",     "sub": "本地 K8s 业务集群",     "kind": "data",   "bind": "127.0.0.1:8679"},
        {"id": "vm",      "title": "VictoriaMetrics","sub": "时序指标库 · 90d",      "kind": "data",   "bind": "127.0.0.1:8428"},
        {"id": "vmalert", "title": "vmalert",        "sub": "20 条告警与 SLO 规则",  "kind": "svc",    "bind": "127.0.0.1:8880"},
        {"id": "grafana", "title": "Grafana",        "sub": "22 块监控与 SLO 面板",  "kind": "app",    "bind": "127.0.0.1:3000"},
    ]


BASE_EDGES: list[dict[str, str]] = [
    {"from": "user", "to": "cf", "label": "HTTPS", "style": "flow"},
    {"from": "cf", "to": "tunnel", "label": "Tunnel", "style": "tunnel"},
    {"from": "tunnel", "to": "edge", "label": "HTTP", "style": "flow"},
    {"from": "edge", "to": "spa", "label": "/*", "style": "flow"},
    {"from": "edge", "to": "gw", "label": "API", "style": "flow"},
    {"from": "edge", "to": "xiaoma", "label": "/assistant", "style": "flow"},
    {"from": "edge", "to": "api", "label": "/agent/api", "style": "flow"},
    {"from": "dev", "to": "gw", "label": "本地代理", "style": "dev"},
    {"from": "dev", "to": "xiaoma", "label": "/assistant", "style": "dev"},
    {"from": "dev", "to": "api", "label": "/agent/api", "style": "dev"},
    {"from": "gw", "to": "rbac", "label": "/rbac", "style": "flow"},
    {"from": "gw", "to": "cicd", "label": "/cicd", "style": "flow"},
    {"from": "gw", "to": "rag", "label": "/rag", "style": "flow"},
    {"from": "gw", "to": "alert", "label": "/alert", "style": "flow"},
    {"from": "gw", "to": "job", "label": "/job", "style": "flow"},
    {"from": "xiaoma", "to": "gw", "label": "MCP 工具", "style": "flow"},
    {"from": "xiaoma", "to": "api", "label": "会话审计", "style": "flow"},
    {"from": "alert", "to": "job", "label": "预案点火", "style": "flow"},
    {"from": "vmalert", "to": "alert", "label": "告警推送", "style": "flow"},
    {"from": "vmalert", "to": "vm", "label": "PromQL", "style": "flow"},
    {"from": "grafana", "to": "vm", "label": "指标查询", "style": "flow"},
    {"from": "api", "to": "pg", "label": "agent 表", "style": "flow"},
    {"from": "rbac", "to": "pg", "label": "权限表", "style": "flow"},
    {"from": "rag", "to": "pg", "label": "pgvector", "style": "flow"},
    {"from": "rag", "to": "stub", "label": "向量/LLM", "style": "flow"},
    {"from": "alert", "to": "pg", "label": "告警表", "style": "flow"},
    {"from": "job", "to": "pg", "label": "调度表", "style": "flow"},
    {"from": "cicd", "to": "pg", "label": "发布表", "style": "flow"},
    {"from": "cicd", "to": "redis", "label": "队列", "style": "flow"},
    {"from": "cicd", "to": "jenkins", "label": "构建", "style": "flow"},
    {"from": "cicd", "to": "harbor", "label": "镜像", "style": "flow"},
    {"from": "cicd", "to": "kind", "label": "apply", "style": "flow"},
]


def _base_probes(pg_host: str, pg_port: int) -> dict[str, dict[str, Any]]:
    return {
        "edge":    {"type": "http", "url": "http://127.0.0.1:18080/"},
        "dev":     {"type": "http", "url": "http://127.0.0.1:4120/"},
        "web":     {"type": "http", "url": "http://127.0.0.1:5173/"},
        "gw":      {"type": "http", "url": "http://127.0.0.1:4121/health"},
        "xiaoma":  {"type": "http", "url": "http://127.0.0.1:4126/health"},
        "api":     {"type": "http", "url": "http://127.0.0.1:4125/health"},
        "rbac":    {"type": "http", "url": "http://127.0.0.1:4122/health"},
        "cicd":    {"type": "http", "url": "http://127.0.0.1:4123/health"},
        "rag":     {"type": "http", "url": "http://127.0.0.1:4124/health"},
        "alert":   {"type": "http", "url": "http://127.0.0.1:4127/health"},
        "job":     {"type": "http", "url": "http://127.0.0.1:4128/job/health"},
        "pg":      {"type": "tcp",  "host": pg_host, "port": pg_port},
        "redis":   {"type": "tcp",  "host": "127.0.0.1", "port": 6379},
        "stub":    {"type": "tcp",  "host": "127.0.0.1", "port": 4199},
        "jenkins": {"type": "http", "url": "http://127.0.0.1:9080/login"},
        "harbor":  {"type": "http", "url": "http://127.0.0.1:5000/v2/"},
        "kind":    {"type": "tcp",  "host": "127.0.0.1", "port": 8679},
        "vm":      {"type": "http", "url": "http://127.0.0.1:8428/health"},
        "vmalert": {"type": "http", "url": "http://127.0.0.1:8880/health"},
        "grafana": {"type": "http", "url": "http://127.0.0.1:3000/api/health"},
    }


STATIC_VIEWS: dict[str, dict[str, Any]] = {
    "local": {
        "title": "本地全栈",
        "desc": "本机已启动的全部控制台、网关、微服务、数据库与监控栈实时探活",
        "caption": "左起本地前端 → 网关与 AI 控制面 → 5 个核心业务微服务 → 数据存储与本地 VictoriaMetrics/Grafana 监控栈",
        "nodes": [
            {"id": "dev",     "col": 0, "row": 0},
            {"id": "edge",    "col": 0, "row": 1},
            {"id": "web",     "col": 0, "row": 2},
            {"id": "gw",      "col": 1, "row": 0},
            {"id": "xiaoma",  "col": 1, "row": 1},
            {"id": "api",     "col": 1, "row": 2},
            {"id": "rbac",    "col": 2, "row": 0},
            {"id": "cicd",    "col": 2, "row": 1},
            {"id": "rag",     "col": 2, "row": 2},
            {"id": "alert",   "col": 2, "row": 3},
            {"id": "job",     "col": 2, "row": 4},
            {"id": "pg",      "col": 3, "row": 0},
            {"id": "redis",   "col": 3, "row": 1},
            {"id": "stub",    "col": 3, "row": 2},
            {"id": "kind",    "col": 3, "row": 3},
            {"id": "vm",      "col": 4, "row": 0},
            {"id": "vmalert", "col": 4, "row": 1},
            {"id": "grafana", "col": 4, "row": 2},
        ],
        "edges": [
            {"from": "dev",     "to": "gw",     "label": "API 代理",   "kind": "primary"},
            {"from": "dev",     "to": "xiaoma", "label": "/assistant", "kind": "link"},
            {"from": "dev",     "to": "api",    "label": "/agent/api", "kind": "link"},
            {"from": "edge",    "to": "gw",     "label": "反代",       "kind": "call"},
            {"from": "gw",      "to": "rbac",   "label": "/rbac",      "kind": "primary"},
            {"from": "gw",      "to": "cicd",   "label": "/cicd",      "kind": "primary"},
            {"from": "gw",      "to": "rag",    "label": "/rag",       "kind": "call"},
            {"from": "gw",      "to": "alert",  "label": "/alert",     "kind": "primary"},
            {"from": "gw",      "to": "job",    "label": "/job",       "kind": "call"},
            {"from": "xiaoma",  "to": "gw",     "label": "MCP 工具",   "kind": "link"},
            {"from": "alert",   "to": "job",    "label": "预案点火",   "kind": "async"},
            {"from": "rbac",    "to": "pg",     "label": "15432",      "kind": "call"},
            {"from": "cicd",    "to": "redis",  "label": "队列",       "kind": "call"},
            {"from": "cicd",    "to": "kind",   "label": "K8s",        "kind": "call"},
            {"from": "rag",     "to": "stub",   "label": "嵌入/LLM",   "kind": "call"},
            {"from": "vmalert", "to": "vm",     "label": "规则评估",   "kind": "call"},
            {"from": "vmalert", "to": "alert",  "label": "告警推送",   "kind": "async"},
            {"from": "grafana", "to": "vm",     "label": "面板查询",   "kind": "call"},
        ],
    },
    "architecture": {
        "title": "网络架构",
        "desc": "公网只穿过一层边缘，所有能力统一经 Gateway 鉴权转发",
        "caption": "云 → 隧道 → edge → Gateway/小马/控制面 → RBAC/CICD/RAG/Alert/Job → PostgreSQL",
        "nodes": [
            {"id": "user",   "col": 0, "row": 0},
            {"id": "cf",     "col": 1, "row": 0},
            {"id": "edge",   "col": 2, "row": 0},
            {"id": "gw",     "col": 3, "row": 0},
            {"id": "xiaoma", "col": 3, "row": 1},
            {"id": "api",    "col": 3, "row": 2},
            {"id": "rbac",   "col": 4, "row": 0},
            {"id": "cicd",   "col": 4, "row": 1},
            {"id": "rag",    "col": 4, "row": 2},
            {"id": "alert",  "col": 4, "row": 3},
            {"id": "job",    "col": 4, "row": 4},
            {"id": "pg",     "col": 5, "row": 2},
        ],
        "edges": [
            {"from": "user",   "to": "cf",     "label": "HTTPS",      "kind": "primary"},
            {"from": "cf",     "to": "edge",   "label": "Tunnel",     "kind": "primary"},
            {"from": "edge",   "to": "gw",     "label": "API",        "kind": "primary"},
            {"from": "edge",   "to": "xiaoma", "label": "/assistant", "kind": "link"},
            {"from": "edge",   "to": "api",    "label": "/agent/api", "kind": "link"},
            {"from": "gw",     "to": "rbac",   "label": "鉴权",       "kind": "primary"},
            {"from": "gw",     "to": "cicd",   "label": "发布",       "kind": "call"},
            {"from": "gw",     "to": "rag",    "label": "检索",       "kind": "call"},
            {"from": "gw",     "to": "alert",  "label": "告警",       "kind": "call"},
            {"from": "gw",     "to": "job",    "label": "调度",       "kind": "call"},
            {"from": "xiaoma", "to": "gw",     "label": "工具调用",   "kind": "link"},
            {"from": "rbac",   "to": "pg",     "label": "权限",       "kind": "call"},
            {"from": "cicd",   "to": "pg",     "label": "任务",       "kind": "call"},
            {"from": "rag",    "to": "pg",     "label": "pgvector",   "kind": "call"},
            {"from": "alert",  "to": "pg",     "label": "信号",       "kind": "call"},
            {"from": "job",    "to": "pg",     "label": "编排",       "kind": "call"},
        ],
    },
    "delivery": {
        "title": "发布链路",
        "desc": "排队、构建、推镜像、滚动到集群，并在观察窗内联动告警守卫",
        "caption": "队列解耦请求与执行；发布完成后联动 ZebraAlert 观察窗，异常可一键回滚至上一快照",
        "nodes": [
            {"id": "edge",    "col": 0, "row": 0},
            {"id": "gw",      "col": 1, "row": 0},
            {"id": "cicd",    "col": 2, "row": 0},
            {"id": "redis",   "col": 2, "row": 1},
            {"id": "pg",      "col": 2, "row": 2},
            {"id": "jenkins", "col": 3, "row": 0},
            {"id": "harbor",  "col": 3, "row": 1},
            {"id": "alert",   "col": 3, "row": 2},
            {"id": "kind",    "col": 4, "row": 0},
        ],
        "edges": [
            {"from": "edge",    "to": "gw",      "label": "/cicd",       "kind": "primary"},
            {"from": "gw",      "to": "cicd",    "label": "POST /deploy","kind": "primary"},
            {"from": "cicd",    "to": "redis",   "label": "入队",        "kind": "primary"},
            {"from": "redis",   "to": "cicd",    "label": "消费",        "kind": "async"},
            {"from": "cicd",    "to": "jenkins", "label": "触发构建",    "kind": "primary"},
            {"from": "jenkins", "to": "harbor",  "label": "推镜像",      "kind": "primary"},
            {"from": "cicd",    "to": "harbor",  "label": "校验 tag",    "kind": "call"},
            {"from": "cicd",    "to": "kind",    "label": "apply",       "kind": "primary"},
            {"from": "cicd",    "to": "alert",   "label": "观察窗守卫",  "kind": "async"},
            {"from": "cicd",    "to": "pg",      "label": "写快照",      "kind": "call"},
            {"from": "kind",    "to": "harbor",  "label": "拉镜像",      "kind": "link"},
        ],
    },
}


def _http_ok(url: str, timeout: float = 1.5, headers: dict[str, str] | None = None) -> tuple[bool, str]:
    try:
        req = urllib.request.Request(url, headers=headers or {})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - 仅探测本机或已登记目标
            return 200 <= r.status < 400, str(r.status)
    except urllib.error.HTTPError as exc:
        return exc.code in (401, 403), str(exc.code)
    except Exception as exc:  # noqa: BLE001
        return False, type(exc).__name__


def _tcp_ok(host: str, port: int, timeout: float = 1.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, "tcp"
    except Exception as exc:  # noqa: BLE001
        return False, type(exc).__name__


def _probe_one(item: tuple[str, dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    node_id, spec = item
    t0 = time.perf_counter()
    if spec["type"] == "http":
        ok, detail = _http_ok(spec["url"])
    else:
        ok, detail = _tcp_ok(spec["host"], int(spec["port"]))
    return node_id, {
        "state": "ok" if ok else "down",
        "detail": detail,
        "ms": int((time.perf_counter() - t0) * 1000),
    }


def _slug(s: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", s.strip().lower()).strip("-")
    return cleaned or "svc"


def _fetch_k8s_workloads(cluster_id: int, token: str | None) -> list[dict[str, Any]]:
    """经网关以调用方身份拉取活跃 K8s 集群工作负载，拿不到时优雅降级为空列表。"""
    if not token:
        return []
    gw = os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121").rstrip("/")
    url = f"{gw}/cicd/api/k8s/clusters/{cluster_id}/workloads"
    try:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=2.5) as resp:  # noqa: S310
            payload = json.loads(resp.read().decode("utf-8"))
            data = payload.get("data") if isinstance(payload, dict) else None
            return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def _parse_probe_cfg(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return json.loads(raw)
        except Exception:  # noqa: BLE001
            try:
                val = ast.literal_eval(raw)
                if isinstance(val, dict):
                    return val
            except Exception:  # noqa: BLE001
                return {}
    return {}


def _discover_business(token: str | None) -> tuple[
    list[dict[str, Any]],
    list[dict[str, str]],
    dict[str, dict[str, Any]],
    dict[str, Any],
    dict[str, int],
]:
    """动态发现被管业务服务、K8s 工作负载、网关业务路由与告警探针。"""
    biz_nodes: list[dict[str, Any]] = []
    biz_edges: list[dict[str, str]] = []
    biz_probes: dict[str, dict[str, Any]] = {}
    firing_by_service: dict[str, int] = {}
    seen_ids: set[str] = set()

    # 1. ZebraAlert：统计各服务未恢复告警数 + 发现本地/业务探针目标
    probe_rows: list[tuple[Any, ...]] = []
    try:
        with _pg_conn("zebra_alert") as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT LOWER(COALESCE(service, '')), count(*) FROM alerts WHERE status = 'firing' GROUP BY 1"
            )
            for svc, cnt in cur.fetchall():
                if svc:
                    firing_by_service[svc] = int(cnt)
            cur.execute(
                """SELECT name, kind, config, entity_id, environment, last_status, last_error
                   FROM probe_targets WHERE enabled = true ORDER BY id"""
            )
            probe_rows = cur.fetchall()
    except Exception:  # noqa: BLE001
        pass

    # 2. ZebraCICD：读取已登记应用、环境部署映射与近 6 小时发布变更
    apps_by_ename: dict[str, dict[str, Any]] = {}
    recent_changes_by_app: dict[int, int] = {}
    active_cluster_id: int | None = None
    try:
        with _pg_conn("zebra_cicd") as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM k8s_clusters WHERE enabled = true AND is_active = true ORDER BY id LIMIT 1"
            )
            crow = cur.fetchone()
            if crow:
                active_cluster_id = int(crow[0])
            cur.execute(
                """SELECT project_id, count(*) FROM deploy_tasks
                   WHERE created_at >= now() - INTERVAL '6 hours' AND project_id IS NOT NULL
                   GROUP BY project_id"""
            )
            for aid, cnt in cur.fetchall():
                recent_changes_by_app[int(aid)] = int(cnt)

            cur.execute(
                """SELECT a.id, a.c_name, a.e_name, a.listen_port, a.health_check_url,
                          COALESCE(
                            (SELECT ad.k8s_namespace FROM application_deployments ad
                             WHERE ad.application_id = a.id ORDER BY ad.id LIMIT 1),
                            'default'
                          ) AS ns
                   FROM applications a ORDER BY a.id"""
            )
            for aid, cname, ename, lport, hurl, ns in cur.fetchall():
                key = (ename or f"app-{aid}").strip()
                apps_by_ename[key] = {
                    "app_id": int(aid),
                    "c_name": cname or key,
                    "e_name": key,
                    "listen_port": lport,
                    "health_check_url": hurl or "/health",
                    "namespace": ns or "default",
                    "recent_changes": recent_changes_by_app.get(int(aid), 0),
                }
    except Exception:  # noqa: BLE001
        pass

    # 3. 拉取活跃 K8s 集群（kind-zebra）实时工作负载并与已登记应用对齐
    workloads = _fetch_k8s_workloads(active_cluster_id, token) if active_cluster_id else []
    wl_by_name: dict[str, dict[str, Any]] = {}
    for w in workloads:
        ns = str(w.get("namespace") or "")
        if ns in SYSTEM_K8S_NAMESPACES:
            continue
        wname = str(w.get("name") or "")
        if wname:
            wl_by_name[wname] = w

    all_app_keys = list(apps_by_ename.keys()) + [k for k in wl_by_name if k not in apps_by_ename]
    for key in all_app_keys:
        app_meta = apps_by_ename.get(key)
        wl = wl_by_name.get(key)
        nid = f"biz-{_slug(key)}"
        if nid in seen_ids:
            continue
        seen_ids.add(nid)

        title = key
        c_name = app_meta["c_name"] if app_meta else key
        ns = str((wl or {}).get("namespace") or (app_meta or {}).get("namespace") or "default")
        changes = int((app_meta or {}).get("recent_changes") or 0)

        if wl:
            ready = int(wl.get("ready") or 0)
            desired = int(wl.get("desired") or 0)
            wstatus = str(wl.get("status") or "")
            is_ok = wstatus == "Healthy" and (desired == 0 or ready >= desired)
            state = "ok" if is_ok else "down"
            sub = f"{c_name} · {ready}/{desired} Ready"
            bind = f"k8s:{ns}/{key}"
            detail = f"{wl.get('kind', 'Deployment')} {ready}/{desired} ({wstatus})"
        else:
            state = "n/a"
            sub = f"{c_name} · 已登记未部署"
            bind = f"ns:{ns} · port:{(app_meta or {}).get('listen_port') or '—'}"
            detail = "CICD 已登记应用，当前集群未检出运行副本"

        alerts_cnt = firing_by_service.get(key.lower(), 0)
        biz_nodes.append({
            "id": nid,
            "title": title,
            "sub": sub,
            "kind": "svc",
            "bind": bind,
            "state": state,
            "detail": detail,
            "ms": 0,
            "service_name": key,
            "cluster_id": active_cluster_id,
            "namespace": ns,
            "alerts_firing": alerts_cnt,
            "recent_changes": changes,
        })
        biz_edges.append({"from": "kind", "to": nid, "label": ns, "style": "flow"})

    # 4. ZebraGateway：发现用户挂载的自定义本地/外部业务路由
    try:
        with _pg_conn("zebra_gateway") as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT prefix, target, description FROM service_routes
                   WHERE deleted_at IS NULL AND enabled = true ORDER BY id"""
            )
            for prefix, target, desc in cur.fetchall():
                pfx = str(prefix or "").strip()
                if not pfx or pfx in BUILTIN_GW_PREFIXES or pfx.startswith("/zbfx"):
                    continue
                svc_key = pfx.lstrip("/").split("/")[0]
                nid = f"gwroute-{_slug(svc_key)}"
                if nid in seen_ids:
                    continue
                seen_ids.add(nid)
                norm_target = str(target or "").replace("host.docker.internal", "127.0.0.1")
                parsed = urllib.parse.urlparse(norm_target)
                host = parsed.hostname or "127.0.0.1"
                port = parsed.port or (443 if parsed.scheme == "https" else 80)
                biz_probes[nid] = {"type": "tcp", "host": host, "port": port}
                biz_nodes.append({
                    "id": nid,
                    "title": svc_key,
                    "sub": (desc or f"网关路由 {pfx}")[:22],
                    "kind": "svc",
                    "bind": f"{host}:{port}",
                    "service_name": svc_key,
                    "alerts_firing": firing_by_service.get(svc_key.lower(), 0),
                    "recent_changes": 0,
                })
                biz_edges.append({"from": "gw", "to": nid, "label": pfx, "style": "flow"})
    except Exception:  # noqa: BLE001
        pass

    # 5. ZebraAlert probe_targets：发现本地探测服务（如 jobdriven-demo 127.0.0.1:4598）
    for pname, pkind, pcfg_raw, entity_id, env_name, last_status, last_err in probe_rows:
        svc_name = str(entity_id or pname or "").strip()
        if not svc_name:
            continue
        nid = f"probe-{_slug(svc_name)}"
        if nid in seen_ids:
            continue
        seen_ids.add(nid)
        cfg = _parse_probe_cfg(pcfg_raw)
        if str(pkind) == "http" and cfg.get("url"):
            url = str(cfg["url"]).replace("host.docker.internal", "127.0.0.1")
            bind = url.replace("http://", "").replace("https://", "").split("/")[0]
            biz_probes[nid] = {"type": "http", "url": url}
        else:
            host = str(cfg.get("host") or "127.0.0.1").replace("host.docker.internal", "127.0.0.1")
            port = int(cfg.get("port") or 80)
            bind = f"{host}:{port}"
            biz_probes[nid] = {"type": "tcp", "host": host, "port": port}

        biz_nodes.append({
            "id": nid,
            "title": svc_name,
            "sub": f"本地探针 · {pname}"[:22],
            "kind": "svc",
            "bind": bind,
            "service_name": svc_name,
            "alerts_firing": firing_by_service.get(svc_name.lower(), 0),
            "recent_changes": 0,
        })
        biz_edges.append({"from": "alert", "to": nid, "label": f"{pkind} 探测", "style": "flow"})

    # 组装「业务服务」视图布局（最多分两列排布业务节点，保持高信噪比）
    view_nodes: list[dict[str, Any]] = [
        {"id": "gw",    "col": 0, "row": 0},
        {"id": "cicd",  "col": 0, "row": 1},
        {"id": "alert", "col": 0, "row": 2},
        {"id": "kind",  "col": 1, "row": 1},
    ]
    view_edges: list[dict[str, Any]] = [
        {"from": "gw",   "to": "cicd",  "label": "/cicd",    "kind": "call"},
        {"from": "gw",   "to": "alert", "label": "/alert",   "kind": "call"},
        {"from": "cicd", "to": "kind",  "label": "集群纳管", "kind": "primary"},
    ]

    split = 4
    for idx, bn in enumerate(biz_nodes):
        col = 2 if idx < split else 3
        row = idx if idx < split else (idx - split)
        view_nodes.append({"id": bn["id"], "col": col, "row": row})

    for be in biz_edges:
        ekind = "primary" if be["from"] in ("kind", "gw") else "link"
        view_edges.append({"from": be["from"], "to": be["to"], "label": be["label"], "kind": ekind})

    biz_view = {
        "title": "业务服务",
        "desc": "动态发现本地 K8s 工作负载、网关挂载路由与主动探针目标，叠加实时告警与近期发布",
        "caption": "数据实时汇总自 ZebraCICD 应用/集群、ZebraGateway 路由表与 ZebraAlert 探针；新启动本地服务挂载网关路由或添加探针后即自动出现",
        "nodes": view_nodes,
        "edges": view_edges,
    }
    return biz_nodes, biz_edges, biz_probes, biz_view, firing_by_service


PLATFORM_ALERT_ALIASES: dict[str, tuple[str, ...]] = {
    "gw": ("zebra-gateway", "gateway"),
    "rbac": ("zebra-rbac", "rbac"),
    "cicd": ("zebra-cicd", "cicd"),
    "rag": ("zebra-rag", "rag"),
    "xiaoma": ("zebra-xiaoma", "xiaoma"),
    "api": ("zebra-agent-api", "agent_api", "agent-api"),
    "alert": ("zebra-alert", "zebraalert", "alert"),
    "job": ("zebra-job", "zebrajob", "job"),
    "vm": ("victoriametrics", "zebra-monitoring"),
    "pg": ("postgres", "postgresql"),
    "redis": ("redis",),
}


def snapshot(force: bool = False, token: str | None = None) -> dict[str, Any]:
    """返回 {nodes, edges, views, focal, summary}；5 秒内复用上一轮探测结果。"""
    now = time.time()
    cached = _cache.get("data")
    if cached and not force and now - _cache["at"] < CACHE_TTL:
        # 若之前缓存由无 token 请求生成、本次带了 token 且业务视图尚无实时 K8s 副本，允许刷新一次
        if not token or cached.get("_has_token"):
            return cached

    pg_host, pg_port = _pg_host_port()
    base_nodes = _base_nodes(pg_host, pg_port)
    probes = _base_probes(pg_host, pg_port)

    biz_nodes, biz_edges, biz_probes, biz_view, firing_by_service = _discover_business(token)
    all_probes = {**probes, **biz_probes}

    health: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        for node_id, res in pool.map(_probe_one, all_probes.items()):
            health[node_id] = res

    nodes: list[dict[str, Any]] = []
    for n in base_nodes:
        h = health.get(n["id"], {"state": "n/a", "detail": "", "ms": 0})
        aliases = PLATFORM_ALERT_ALIASES.get(n["id"], (n["id"],))
        acnt = sum(firing_by_service.get(a, 0) for a in aliases)
        nodes.append({
            **n,
            "state": h["state"],
            "detail": h["detail"],
            "ms": h["ms"],
            "alerts_firing": acnt,
            "recent_changes": 0,
        })

    for bn in biz_nodes:
        if bn["id"] in health:
            h = health[bn["id"]]
            nodes.append({**bn, "state": h["state"], "detail": h["detail"], "ms": h["ms"]})
        else:
            nodes.append(bn)

    views = {
        "business": biz_view,
        **STATIC_VIEWS,
    }
    focal = {
        "business": "kind",
        "local": "gw",
        "architecture": "gw",
        "delivery": "cicd",
    }

    ok = sum(1 for n in nodes if n["state"] == "ok")
    down = sum(1 for n in nodes if n["state"] == "down")
    data = {
        "nodes": nodes,
        "edges": BASE_EDGES + biz_edges,
        "views": views,
        "focal": focal,
        "_has_token": bool(token),
        "summary": {
            "ok": ok,
            "down": down,
            "business_count": len(biz_nodes),
            "risks": [n["id"] for n in nodes if n["kind"] == "risk"],
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
    }
    _cache.update({"at": now, "data": data})
    return data
