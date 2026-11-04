"""ZebraOps MCP Server —— 把契约收敛出的工具暴露给 AI Agent。

设计约束（系列第 4 篇的四条边界）：
1. agent 不直连数据库 / K8s，一切动作都走网关 HTTP 接口
2. 授权由 Gateway + RBAC 决定（server 只带 token，on-behalf-of）
3. 写操作必须 dry-run → 建审批单 → 人工 approve → 才能执行，参数指纹防复用
4. 每次调用落审计：JSONL + PG 的 agent_tool_call（写操作还关联 agent_approval）

写操作默认关闭：ZEBRA_ALLOW_WRITE=1 才注册 write 动作；destructive 永不在 v1 注册。

本文件只负责「传输层装配」：目录、验证规则、工具实现都在 registry.py，
网关客户端在 gateway_client.py —— 小马（assistant）复用同一套。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# 允许「作为脚本直接跑」和「作为包导入」两种方式
try:
    from .control_tools import register_control_tools
    from .knowledge_tools import register_knowledge_tools
    from .gateway_client import GatewayClient
    from .registry import ALLOW_WRITE, load_catalog, load_hints, load_verify_rules, make_tool_impl
    from .store import Store
except ImportError:                                   # 直接 python server.py 时
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from control_tools import register_control_tools  # type: ignore[no-redef]
    from knowledge_tools import register_knowledge_tools  # type: ignore[no-redef]
    from gateway_client import GatewayClient          # type: ignore[no-redef]
    from registry import (                            # type: ignore[no-redef]
        ALLOW_WRITE, load_catalog, load_hints, load_verify_rules, make_tool_impl,
    )
    from store import Store                           # type: ignore[no-redef]

# 兼容 mcp 1.x / 2.x：2.x 把 FastMCP 更名为 MCPServer，且构造参数不同
try:                                                  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Backend
    _V2 = True
except ImportError:                                   # mcp < 2
    from mcp.server.fastmcp import FastMCP as _Backend
    _V2 = False


def make_server(name: str, instructions: str):
    if _V2:
        return _Backend(name=name, instructions=instructions)
    return _Backend(name, instructions=instructions)


ROOT = Path(__file__).resolve().parents[2]
GATEWAY = os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121")
USER = os.environ.get("ZEBRA_USER", "admin")


def _resolve_password(user: str) -> str:
    """agent-* 账号的密码只放 deploy/.env，不写进配置文件。"""
    if os.environ.get("ZEBRA_PASSWORD"):
        return os.environ["ZEBRA_PASSWORD"]
    if user.startswith("agent"):
        env = ROOT / "deploy" / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.startswith("ZEBRA_AGENT_PASSWORD="):
                    return line.split("=", 1)[1].strip()
    return "admin"


PASSWORD = _resolve_password(USER)
AUDIT_LOG = Path(os.environ.get("ZEBRA_AUDIT_LOG", ROOT / "logs" / "tool_calls.jsonl"))


def build_server():
    catalog = load_catalog()
    client = GatewayClient(GATEWAY, USER, PASSWORD)
    store = Store(AUDIT_LOG, actor=os.environ.get("ZEBRA_ACTOR", "zebra-mcp"))
    mcp = make_server(
        "zebraops",
        ("ZebraOps 运维平台的工具面。所有调用经网关鉴权，等价于当前登录用户的操作；"
         + ("写操作已开放，但每次都要先拿 approval_id。" if ALLOW_WRITE else "写操作未开放（只读）。")
         + "危险操作（destructive）一律不提供。"),
    )

    registered = 0
    registry = {t["name"]: {a["id"]: a for a in t["actions"]} for t in catalog["tools"]}
    rules = load_verify_rules()
    hints = load_hints()
    for tool in catalog["tools"]:
        impl = make_tool_impl(tool, client, store, registry, rules, hints)
        if impl is None:
            continue
        # 描述只写「实际暴露的动作」：catalog 里那句 "支持 create/delete/update"
        # 是全量动作，只读模式下会误导模型去点一个根本不存在的 action。
        mcp.tool(
            name=tool["name"],
            description=(f"{tool['service']} · {tool['resource']}；风险上限 {tool['risk_max']}。"
                         f"可用 action：{getattr(impl, '_action_help', '')}"),
        )(impl)
        registered += 1

    if os.environ.get("ZEBRA_CONTROL_API", "http://127.0.0.1:4125") and             os.environ.get("ZEBRA_ENABLE_CONTROL_TOOLS", "1") == "1":
        registered += register_control_tools(mcp, lambda: client.token)

    # 知识库：走网关 /rag/query，和业务工具同一套鉴权
    if os.environ.get("ZEBRA_ENABLE_KNOWLEDGE_TOOLS", "1") == "1":
        registered += register_knowledge_tools(mcp, lambda: client.token, GATEWAY)

    print(f"[zebra-mcp] 已注册 {registered} 个工具 · 网关 {GATEWAY} · "
          f"写操作={'开' if ALLOW_WRITE else '关'} · "
          f"审计={'PG+JSONL' if store.available else 'JSONL'}",
          file=sys.stderr, flush=True)
    return mcp


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
