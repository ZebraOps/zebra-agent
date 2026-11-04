"""生成 ZebraOps 全系统网络架构图（单文件 HTML + 内嵌 SVG，无外部依赖）。

为什么用脚本生成而不是手画 SVG：节点位置、连线锚点、标签避让都要算，
手写 40 多个坐标改一次就是灾难。这里用列式布局自动排版。
"""
from __future__ import annotations

import html
from pathlib import Path

W, H = 1820, 1020
COL_W = 210
GAP = 46

# 列定义：(x 起始, 标题)
COLS = [
    ("互联网", 40),
    ("Cloudflare", 296),
    ("本机边界", 552),
    ("入口", 808),
    ("应用层", 1064),
    ("后端服务", 1320),
    ("数据 / 运行时", 1410),
]

NODES: list[dict] = []


def node(key, title, sub, col, stack=0, kind="svc", ports="", height=74, width=180):
    NODES.append({
        "key": key, "title": title, "sub": sub, "col": col, "stack": stack,
        "kind": kind, "ports": ports, "height": height, "width": width,
    })


# ---- 互联网 ----
node("user", "用户浏览器", "https://zebra.zops.org.cn", 0, 0, "ext", "443")

# ---- Cloudflare ----
node("cf", "Cloudflare Edge", "TLS 终止 · 托管 WAF · Access 身份", 1, 0, "cloud", "443")

# ---- 本机边界 ----
node("tunnel", "cloudflared 隧道", "出站连接，无入站端口", 2, 0, "tunnel", "outbound")
node("fw", "Windows 防火墙", "三个 profile 当前为关闭（待开）", 2, 1, "warn")

# ---- 入口 ----
node("edge", "zebra-edge · nginx", "静态托管 + 反代 + 登录限速", 3, 0, "edge", "127.0.0.1:18080")

# ---- 应用层 ----
node("spa", "admin 静态包", "构建产物 dist（React + antd）", 4, 0, "app", "静态")
node("gw", "ZebraGateway", "路由 / 鉴权 / 权限交集", 4, 1, "app", "127.0.0.1:4121")
node("xiaoma", "小马 assistant", "会话 / 工具编排 / 审计", 4, 2, "app", "127.0.0.1:4126")
node("api", "控制面 agent_api", "事件 / 审批 / 记忆", 4, 3, "app", "127.0.0.1:4125")

# ---- 后端服务 ----
node("rbac", "ZebraRBAC", "用户 · 角色 · 权限 · 组织", 5, 0, "svc", "127.0.0.1:4122")
node("cicd", "ZebraCICD", "发布流水线 · K8s 操作", 5, 1, "svc", "127.0.0.1:4123（容器）")
node("rag", "ZebraRAG", "文档入库 · pgvector 检索", 5, 2, "svc", "127.0.0.1:4124")

# ---- 数据 / 运行时 ----
node("pg", "PostgreSQL", "4 个库 + pgvector", 6, 0, "data", "127.0.0.1:5432")
node("redis", "Redis", "队列（asynq）· 无密码", 6, 1, "risk", "0.0.0.0:6379")
node("jenkins", "Jenkins", "构建执行器", 6, 2, "data", "127.0.0.1:9080")
node("harbor", "Registry", "镜像仓库（kind 拉取需要）", 6, 3, "risk", "0.0.0.0:5000")
node("kind", "kind 集群 zebra", "部署目标（control-plane）", 6, 4, "data", "127.0.0.1:8679")

# ---- 开发侧（本机）----
node("dev", "Vite dev server", "仅开发可用，不对公网开放", 3, 2, "dev", "127.0.0.1:4120")

EDGES = [
    # (from, to, label, style)
    ("user", "cf", "HTTPS", "flow"),
    ("cf", "tunnel", "Tunnel（出站）", "flow"),
    ("tunnel", "edge", "HTTP", "flow"),
    ("edge", "spa", "/*", "flow"),
    ("edge", "gw", "/rbac /admin /cicd", "flow"),
    ("edge", "xiaoma", "/assistant（SSE）", "flow"),
    ("edge", "api", "/agent/api", "flow"),
    ("gw", "rbac", "鉴权 + 权限", "flow"),
    ("gw", "cicd", "发布", "flow"),
    ("gw", "rag", "检索", "flow"),
    ("xiaoma", "gw", "MCP 工具（on-behalf-of JWT）", "flow"),
    ("xiaoma", "api", "会话写入", "flow"),
    ("api", "pg", "agent 表", "flow"),
    ("rbac", "pg", "用户/权限", "flow"),
    ("rag", "pg", "pgvector", "flow"),
    ("cicd", "pg", "任务/部署", "flow"),
    ("cicd", "redis", "队列", "flow"),
    ("cicd", "jenkins", "触发构建", "flow"),
    ("cicd", "harbor", "推镜像", "flow"),
    ("cicd", "kind", "kubectl apply", "flow"),
    ("dev", "gw", "本地开发", "dev"),
]


def col_x(col: int) -> int:
    # 最后一列与前行距收紧，避免右侧标签被裁
    xs = [40, 300, 560, 820, 1080, 1340, 1560]
    return xs[col]


def layout() -> dict[str, dict]:
    pos = {}
    by_col: dict[int, list[dict]] = {}
    for n in NODES:
        by_col.setdefault(n["col"], []).append(n)
    for col, items in by_col.items():
        items.sort(key=lambda n: n["stack"])
        total = len(items) * 74 + (len(items) - 1) * 30
        y = (H - 150 - total) / 2 + 60
        for n in items:
            w = 200 if n["col"] in (0, 1, 6) else 200
            pos[n["key"]] = {"x": col_x(col), "y": y, "w": w, "h": n["height"], "n": n}
            y += n["height"] + 30
    return pos


KIND_STYLE = {
    "ext":     ("#e7f6f4", "#14b8a6", "#0f766e"),
    "cloud":   ("#fff7ed", "#f59e0b", "#b45309"),
    "tunnel":  ("#eef2ff", "#6366f1", "#4338ca"),
    "warn":    ("#fef2f2", "#ef4444", "#b91c1c"),
    "edge":    ("#ecfeff", "#0891b2", "#155e75"),
    "app":     ("#f8fafc", "#94a3b8", "#334155"),
    "svc":     ("#f0fdfa", "#14b8a6", "#0f766e"),
    "data":    ("#f5f3ff", "#8b5cf6", "#5b21b6"),
    "dev":     ("#fefce8", "#a16207", "#854d0e"),
    "risk":    ("#fef2f2", "#ef4444", "#b91c1c"),
}


def esc(s: str) -> str:
    return html.escape(s)


def build_svg() -> str:
    pos = layout()
    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" font-family="Inter, PingFang SC, Microsoft YaHei, sans-serif">'
    )
    parts.append("""
<defs>
  <style>
    .t-title { font-size: 15px; font-weight: 700; fill: #0f172a; }
    .t-sub   { font-size: 11.5px; fill: #64748b; }
    .t-port  { font-size: 10.5px; fill: #94a3b8; font-family: ui-monospace, Consolas, monospace; }
    .t-col   { font-size: 11px; font-weight: 700; fill: #94a3b8; letter-spacing: .12em; }
    .t-edge  { font-size: 11px; fill: #475569; }
    .flow    { fill: none; stroke: #14b8a6; stroke-width: 1.6; stroke-dasharray: 6 7;
               animation: dash 1.6s linear infinite; }
    .flow-slow { fill: none; stroke: #6366f1; stroke-width: 1.6; stroke-dasharray: 6 7;
               animation: dash 2.4s linear infinite; }
    .dev     { fill: none; stroke: #a16207; stroke-width: 1.4; stroke-dasharray: 3 6;
               animation: dash 3.2s linear infinite; }
    .halo    { animation: pulse 3.2s ease-in-out infinite; }
    @keyframes dash { to { stroke-dashoffset: -26; } }
    @keyframes pulse { 0%,100% { opacity: .35 } 50% { opacity: .85 } }
    @media (prefers-reduced-motion: reduce) {
      .flow, .flow-slow, .dev { animation: none; }
      .halo { animation: none; opacity: .5; }
    }
  </style>
  <marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
    <path d="M0,0 L10,5 L0,10 z" fill="#14b8a6"/>
  </marker>
  <marker id="arrd" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
    <path d="M0,0 L10,5 L0,10 z" fill="#a16207"/>
  </marker>
</defs>
""")

    # 标题
    parts.append(f'<text x="40" y="44" style="font-size:22px;font-weight:700;fill:#0f172a">ZebraOps 全系统网络架构</text>')
    parts.append(f'<text x="40" y="66" style="font-size:12px;fill:#64748b">2026-11-04 · 入口收敛后 · 端口均为实测值</text>')

    # 列标题
    for name, x in [("① 互联网", 40), ("② Cloudflare", 300), ("③ 本机边界", 560),
                    ("④ 入口", 820), ("⑤ 应用层", 1080), ("⑥ 后端服务", 1340), ("⑦ 数据 / 运行时", 1560)]:
        parts.append(f'<text x="{x}" y="104" class="t-col">{esc(name)}</text>')

    # 连线（先画，压在节点下面）
    for a, b, label, style in EDGES:
        pa, pb = pos[a], pos[b]
        x1, y1 = pa["x"] + pa["w"], pa["y"] + pa["h"] / 2
        x2, y2 = pb["x"], pb["y"] + pb["h"] / 2
        if style == "dev":
            cls, marker = "dev", "arrd"
        elif a == "cf":
            cls, marker = "flow-slow", "arr"
        else:
            cls, marker = "flow", "arr"
        # 曲线：横向为主，纵向做三次贝塞尔
        mx = (x1 + x2) / 2
        d = f"M {x1} {y1} C {mx} {y1} {mx} {y2} {x2 - 4} {y2}"
        parts.append(f'<path d="{d}" class="{cls}" marker-end="url(#{marker})"/>')
        if label:
            lx, ly = mx, (y1 + y2) / 2 - 5
            parts.append(
                f'<text x="{lx}" y="{ly}" class="t-edge" text-anchor="middle">{esc(label)}</text>'
            )

    # 节点
    for key, p in pos.items():
        n = p["n"]
        bg, stroke, fg = KIND_STYLE[n["kind"]]
        x, y, w, h = p["x"], p["y"], p["w"], p["h"]
        if n["kind"] == "edge":
            parts.append(f'<rect x="{x-4}" y="{y-4}" width="{w+8}" height="{h+8}" rx="14" fill="none" stroke="{stroke}" stroke-opacity=".35" class="halo"/>')
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{bg}" stroke="{stroke}" stroke-width="1.2"/>')
        parts.append(f'<rect x="{x}" y="{y}" width="3.5" height="{h}" rx="2" fill="{stroke}"/>')
        parts.append(f'<text x="{x+14}" y="{y+27}" class="t-title" fill="{fg}">{esc(n["title"])}</text>')
        parts.append(f'<text x="{x+14}" y="{y+47}" class="t-sub">{esc(n["sub"])}</text>')
        if n["ports"]:
            parts.append(f'<text x="{x+14}" y="{y+65}" class="t-port">{esc(n["ports"])}</text>')

    # 图例
    ly = H - 58
    parts.append(f'<line x1="40" y1="{ly-14}" x2="{W-40}" y2="{ly-14}" stroke="#e2e8f0"/>')
    legend = [
        ("flow", "请求链路（实时代理）"),
        ("flow-slow", "隧道链路（出站连接）"),
        ("dev", "仅本机开发"),
    ]
    lx = 40
    for cls, text in legend:
        parts.append(f'<line x1="{lx}" y1="{ly}" x2="{lx+42}" y2="{ly}" class="{cls}"/>')
        parts.append(f'<text x="{lx+50}" y="{ly+4}" class="t-sub">{esc(text)}</text>')
        lx += 220
    parts.append(f'<text x="{W-40}" y="{ly+4}" class="t-sub" text-anchor="end">'
                 f'红框 = 待收口的风险项（防火墙关闭 / Redis 无密码 / Registry 对局域网开放）</text>')

    parts.append("</svg>")
    return "\n".join(parts)


def main() -> None:
    svg = build_svg()
    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>ZebraOps 全系统网络架构</title>
<style>
  html, body {{ margin: 0; padding: 0; background: #f8fafc; }}
  .wrap {{ padding: 24px; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 14px;
           box-shadow: 0 8px 28px rgba(15,23,42,.06); overflow: hidden; }}
</style>
</head>
<body>
<div class="wrap"><div class="card">
{svg}
</div></div>
</body>
</html>
"""
    out = Path(__file__).with_name("arch.html")
    out.write_text(doc, encoding="utf-8")
    print("written:", out, len(doc), "bytes")


if __name__ == "__main__":
    main()
