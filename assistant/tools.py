"""把工具目录变成「模型能用 + 能执行」的工具集。

与小马的关系：loop 拿到 schemas 交给模型；模型返回 tool_call 时，loop 用 dispatch 执行。
执行走的是**调用者自己的 JWT**，所以权限天然等于这个用户，不需要额外判断。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from mcp_server.zebra_mcp.gateway_client import GatewayClient
from mcp_server.zebra_mcp.registry import (ROOT, load_catalog, load_hints, load_verify_rules,
                                          make_tool_impl)
from mcp_server.zebra_mcp.store import Store


@dataclass
class Toolset:
    schemas: list[dict] = field(default_factory=list)
    impls: dict[str, Callable[..., dict]] = field(default_factory=dict)
    names: list[str] = field(default_factory=list)

    def dispatch(self, name: str, args: dict | None = None) -> dict:
        impl = self.impls.get(name)
        if impl is None:
            return {"error": "unknown_tool", "tool": name, "available": sorted(self.names)}
        args = args or {}
        if "action" not in args:
            return {"error": "missing_action", "tool": name}
        allowed = getattr(impl, "_exposed_actions", [])
        if args["action"] not in allowed:
            return {"error": "unknown_action", "tool": name, "action": args["action"],
                    "available": allowed}
        try:
            return impl(
                action=args["action"],
                params=args.get("params") or {},
                query=args.get("query") or {},
                body=args.get("body"),
            )
        except TypeError as exc:                     # impl 签名不匹配时明确报错，不静默吞
            return {"error": "bad_arguments", "detail": str(exc)}


def _schema_for(tool: dict, actions: list[dict]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": tool["name"],
            "description": f"{tool['service']} · {tool['resource']}；可用 action："
                           + "、".join(f"{a['id']}({a['risk']})" for a in actions),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": [a["id"] for a in actions],
                               "description": "要执行的动作"},
                    "params": {"type": "object", "description": "路径参数，如 {\"id\": 1}"},
                    "query": {"type": "object", "description": "查询参数，如 {\"page\": 1}"},
                    "body": {"type": "object", "description": "请求体（写操作用）"},
                },
                "required": ["action"],
            },
        },
    }


def build_toolset(gateway_base: str, user_token: str, allow_write: bool = False,
                  catalog_path: Path | None = None, actor: str = "xiaoma") -> Toolset:
    catalog = load_catalog(catalog_path)
    client = GatewayClient(gateway_base, token=user_token)
    # 工具调用必须留审计：与小马的所有动作同一条链（agent_tool_call）
    store = Store(Path(ROOT / "logs" / "tool_calls.jsonl"), actor=actor)
    rules, hints = load_verify_rules(), load_hints()
    registry = {t["name"]: {a["id"]: a for a in t["actions"]} for t in catalog["tools"]}

    ts = Toolset()
    for tool in catalog["tools"]:
        exposed = [a for a in tool["actions"]
                   if a["risk"] == "read" or (allow_write and a["risk"] == "write")]
        if not exposed:
            continue
        impl = make_tool_impl(tool, client, store=store, registry=registry, rules=rules, hints=hints)
        if impl is None:
            continue
        impl._exposed_actions = [a["id"] for a in exposed]     # dispatch 用它做二次校验
        ts.impls[tool["name"]] = impl
        ts.names.append(tool["name"])
        ts.schemas.append(_schema_for(tool, exposed))
    return ts
