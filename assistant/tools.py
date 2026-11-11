"""把工具目录变成「模型能用 + 能执行」的工具集。

与小马的关系：loop 拿到 schemas 交给模型；模型返回 tool_call 时，loop 用 dispatch 执行。
执行走的是**调用者自己的 JWT**，所以权限天然等于这个用户，不需要额外判断。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from mcp_server.zebra_mcp.gateway_client import GatewayClient
from mcp_server.zebra_mcp.registry import (ROOT, load_catalog, load_hints, load_verify_rules,
                                          make_tool_impl)
from mcp_server.zebra_mcp.store import Store


def _auto_advance(control_api: str, token: str, approval_id: int) -> dict | None:
    """写操作执行完，通知控制面按真实数据推进关联事件。失败不影响回答。"""
    import json as _json
    import urllib.request

    body = _json.dumps({"approval_id": int(approval_id), "actor": "xiaoma"}).encode()
    req = urllib.request.Request(f"{control_api}/api/incidents/auto-advance", data=body,
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"})
    try:
        return _json.loads(urllib.request.urlopen(req, timeout=15).read())
    except Exception as exc:                          # noqa: BLE001
        print(f"[xiaoma] 事件自动推进失败（approval={approval_id}）：{exc}", flush=True)
        return None


DOMAIN_PREFIXES = {"rbac", "cicd", "gateway"}
# 常驻工具：不属于任何业务域，收窄时必须保留（技能/记忆/控制面读工具）
ALWAYS_ON = {"load_skill", "remember", "recall_history", "load_tools",
             "incident_list", "approval_list"}

# 页面路径 → 业务域。认不出来就给全部工具（不猜）。
# 必须跟前端 src/router/routes.tsx 的真实路由对齐：/org/* 和 /permission/* 属于 rbac，
# /publish/* 属于 cicd，/gateway/* 属于 gateway。改路由时这里要一起改。
_PATH_DOMAINS = (
    ("rbac", ("/org", "/permission", "/rbac")),
    ("cicd", ("/publish", "/cicd")),
    ("gateway", ("/gateway",)),
)


def domain_for_path(path: str | None) -> str | None:
    p = (path or "").lower()
    for domain, needles in _PATH_DOMAINS:
        if any(n in p for n in needles):
            return domain
    return None


@dataclass
class Toolset:
    control_api: str = ""
    token: str = ""
    schemas: list[dict] = field(default_factory=list)
    impls: dict[str, Callable[..., dict]] = field(default_factory=dict)
    direct: dict[str, Callable[..., dict]] = field(default_factory=dict)   # 不可按 action 收敛的工具
    names: list[str] = field(default_factory=list)
    # 收窄工具面用：_all_schemas 是全集，schemas 按页面域过滤后的视图
    _all_schemas: list[dict] = field(default_factory=list, repr=False)
    _all_names: list[str] = field(default_factory=list, repr=False)
    _domains: set[str] = field(default_factory=set, repr=False)

    def set_focus(self, domain: str | None, *, expand: bool = False) -> list[str]:
        """按页面域收窄工具面，减少每次请求都要带的 schema 体积。

        域只有 rbac / cicd / gateway 三个；认识了域之外的工具（外部 MCP、demo、
        控制面、技能、记忆）一律常驻，不参与收窄，避免把能力裁掉。
        domain=None 或未知 → 全部工具（退化成原来的行为）。
        """
        if not self._all_schemas:
            self._all_schemas = list(self.schemas)
            self._all_names = list(self.names)
        if domain is None:
            self._domains = set()
        elif domain in DOMAIN_PREFIXES:
            self._domains = (self._domains | {domain}) if expand else {domain}
        else:
            self._domains = set()
        doms = self._domains
        keep: list[dict] = []
        for sc in self._all_schemas:
            name = sc["function"]["name"]
            if not doms or name in ALWAYS_ON:
                keep.append(sc)
                continue
            prefix = name.split("_", 1)[0]
            if prefix in doms or prefix not in DOMAIN_PREFIXES:
                keep.append(sc)
        self.schemas = keep
        self.names = [sc["function"]["name"] for sc in keep]
        return self.names

    def dispatch(self, name: str, args: dict | None = None) -> dict:
        fn = self.direct.get(name)
        if fn is not None:
            try:
                return fn(**(args or {}))
            except TypeError as exc:
                return {"error": "bad_arguments", "detail": str(exc)}
        # 工具面按页收窄后，impls 里仍然留着全部实现；这里必须按「当前暴露的」再拦一道，
        # 否则模型凭记忆猜个名字就能调到本页没给它的工具，收窄就只剩省 token 的作用了。
        if self._all_names and name not in self.names:
            domain = next((d for d in DOMAIN_PREFIXES if name.startswith(d + "_")), None)
            return {"error": "tool_not_loaded", "tool": name,
                    "hint": f"当前页面只加载了部分工具；先调 load_tools(domain=\"{domain or 'rbac'}\")",
                    "loaded": sorted(self.names)}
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
            out = impl(
                action=args["action"],
                params=args.get("params") or {},
                query=args.get("query") or {},
                body=args.get("body"),
                approval_id=args.get("approval_id"),
                dry_run=bool(args.get("dry_run")),
            )
            # 真执行过写操作 → 让控制面按 tool_call 的验证结果推进事件
            if args.get("approval_id") and self.control_api and isinstance(out, dict)                     and out.get("http_status"):
                adv = _auto_advance(self.control_api, self.token, args["approval_id"])
                if adv and adv.get("ok"):
                    out["_incident_auto"] = adv
            return out
        except TypeError as exc:                     # impl 签名不匹配时明确报错，不静默吞
            return {"error": "bad_arguments", "detail": str(exc)}
        except Exception as exc:                     # noqa: BLE001 - 一次工具失败不能炸掉整轮
            return {"error": "tool_failed", "tool": name, "detail": str(exc)[:300]}


def _zh_map() -> dict:
    """工具/动作的中文说明（tools/descriptions.zh.yaml），读不到就当没有。"""
    try:
        from assistant.capability import _zh
        return _zh() or {}
    except Exception:                                   # noqa: BLE001 - 说明缺失不该影响可用性
        return {}


def _schema_for(tool: dict, actions: list[dict], allow_write: bool = False, zh: dict | None = None) -> dict:
    """把动作清单写进工具的 description。

    原来只拼 `action(risk)` 列表，模型不知道每个动作要什么参数、干什么用：
    实测它会拿 `id` 去试 `cluster_id`，一个查 ConfigMap 的动作试了 6 步。
    现在每个动作带上「一句话说明 + 路径参数名」，模型第一次就能传对。
    """
    zh = zh or {}
    info = zh.get(tool["name"]) or {}
    title = info.get("title") or tool["resource"]
    tool_desc = info.get("desc") or tool.get("description") or ""
    act_zh = info.get("actions") or {}

    lines = []
    for a in actions:
        params = "、".join(a.get("params") or []) or "无"
        meaning = act_zh.get(a["id"]) or f"{a['method']} {a['path']}"
        lines.append(f"- {a['id']}（{a['risk']}）：{meaning}｜路径参数：{params}")

    return {
        "type": "function",
        "function": {
            "name": tool["name"],
            "description": title + "。" + tool_desc + " 可用动作：" + "；".join(lines),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": [a["id"] for a in actions],
                               "description": "要执行的动作（见上面的动作清单）"},
                    "params": {"type": "object",
                               "description": "路径参数，键名必须与所选动作的「路径参数」一致，如 {\"cluster_id\": 1}"},
                    "query": {"type": "object", "description": "查询参数，如 {\"namespace\": \"default\"}"},
                    "body": {"type": "object", "description": "请求体（写操作用）"},
                    **({"dry_run": {"type": "boolean",
                                    "description": "写操作：true 表示只预览不执行，不产生审批单"},
                        "approval_id": {"type": "integer",
                                        "description": "写操作：人工已批准后，带上审批单号才真正执行"}}
                       if allow_write and any(a["risk"] != "read" for a in actions) else {}),
                },
                "required": ["action"],
            },
        },
    }


def build_toolset(gateway_base: str, user_token: str, allow_write: bool = False,
                  catalog_path: Path | None = None, actor: str = "xiaoma",
                  trace_id: str | None = None, subjects: list[str] | None = None,
                  skills: list[dict] | None = None,
                  on_skill: Callable[[str], None] | None = None,
                  session_id: int | None = None,
                  external_servers: list[dict] | None = None,
                  memory_user: str | None = None,
                  on_memory: Callable[[str, str], None] | None = None,
                  can_invoke: Callable[[str, str, str], bool] | None = None) -> Toolset:
    """构建工具集。

    subjects 形如 ["user:<sub>", "role:<角色名>"]：用于能力绑定裁剪。
    没有为该主体配置任何绑定时不额外限制（只读工具全给），配了才收窄。
    """
    catalog = load_catalog(catalog_path)
    client = GatewayClient(gateway_base, token=user_token)
    # 工具调用必须留审计：与小马的所有动作同一条链（agent_tool_call）
    audit_log = Path(os.environ.get("ZEBRA_AUDIT_LOG", ROOT / "logs" / "tool_calls.jsonl"))
    store = Store(audit_log, actor=actor, trace_id=trace_id)
    store.session_id = session_id          # 审批单要记住属于哪个对话，批准后才能自动续跑
    rules, hints = load_verify_rules(), load_hints()
    zh = _zh_map()
    registry = {t["name"]: {a["id"]: a for a in t["actions"]} for t in catalog["tools"]}

    from assistant import capability

    enabled_map = capability.enabled_tools() or {}
    allowed_tools = capability.allowed_targets(subjects or [], "tool")

    # 手工登记的工具（source='manual'）也并进来，形状与 catalog 一致
    all_tools = list(catalog["tools"]) + capability.manual_tools()

    ts = Toolset(control_api=os.environ.get("ZEBRA_CONTROL_API", "http://127.0.0.1:4125"),
                 token=user_token)
    for tool in all_tools:
        if enabled_map.get(tool["name"]) is False:
            continue                                  # 管理页停用
        if allowed_tools is not None and tool["name"] not in allowed_tools:
            continue                                  # 能力绑定未放行
        exposed = [a for a in tool["actions"]
                   if a["risk"] == "read" or (allow_write and a["risk"] == "write")]
        if not exposed:
            continue
        impl = make_tool_impl(tool, client, store=store, registry=registry, rules=rules,
                              hints=hints, allow_write=allow_write, can_invoke=can_invoke)
        if impl is None:
            continue
        impl._exposed_actions = [a["id"] for a in exposed]     # dispatch 用它做二次校验
        ts.impls[tool["name"]] = impl
        ts.names.append(tool["name"])
        ts.schemas.append(_schema_for(tool, exposed, allow_write=allow_write, zh=zh))

    # 控制面（事件 / 审批）：只读工具永远可用；开事件 / 推状态属于写操作，受 allow_write 门控。
    # 审批（approve/decide）永远不提供 —— 那是人的权力。
    control = build_control_tools(user_token, os.environ.get("ZEBRA_CONTROL_API", "http://127.0.0.1:4125"),
                                  actor=actor)
    allowed_control = {"incident_list", "approval_list"}
    if allow_write:
        allowed_control |= {"incident_open", "incident_advance"}
    ts.direct = {k: v for k, v in control.items() if k in allowed_control}
    ts.names.extend(ts.direct.keys())
    ts.schemas.extend([sc for sc in _CONTROL_SCHEMAS if sc["function"]["name"] in allowed_control])

    # 外部 MCP 服务器：常驻会话，把它们的工具也接入（名字前缀 mcp_<server>__<tool>）
    if external_servers:
        from assistant import mcp_runtime
        taken = set(ts.names)
        for srv in external_servers:
            sess = mcp_runtime.session_for(srv)
            for tool_def in sess.list_tools():
                # 控制面写工具（开事件/推进状态）必须走内部受控路径，不能从外部再挂一份绕过 allow_write
                if tool_def["name"] in ("incident_open", "incident_advance"):
                    continue
                if tool_def["name"] in ts.names:
                    continue                       # 平台原生已有同名工具，不重复挂一份
                fname = mcp_runtime.tool_name(srv["name"], tool_def["name"])
                if fname in taken:
                    fname = fname[:56] + "_x"
                schema = tool_def.get("input_schema") or {"type": "object", "properties": {}}
                if not isinstance(schema, dict) or schema.get("type") != "object":
                    schema = {"type": "object", "properties": {}}

                def _call(_sess=sess, _tool=tool_def["name"], **_kwargs):
                    return _sess.call(_tool, _kwargs)

                ts.direct[fname] = _call
                ts.names.append(fname)
                taken.add(fname)
                ts.schemas.append({
                    "type": "function",
                    "function": {
                        "name": fname,
                        "description": (f"[外部 MCP：{srv['name']}] "
                                        + (tool_def.get("description") or tool_def["name"]))[:900],
                        "parameters": schema,
                    },
                })

    # 记忆：模型可以主动记住关于这个人/这件事的长期信息，也能回捞旧对话
    if memory_user:
        from assistant import memory as mem

        def remember(content: str, kind: str = "fact") -> dict:
            try:
                mid = mem.add(memory_user, content, kind=kind, source="model",
                              source_session=session_id)
            except ValueError as exc:
                return {"error": "bad_memory", "detail": str(exc)}
            if on_memory:
                try:
                    on_memory(content, kind)
                except Exception:                     # noqa: BLE001
                    pass
            return {"ok": True, "id": mid, "note": "以后每次对话都会带上这条记忆"}

        def recall_history(keyword: str, limit: int = 6) -> dict:
            items = mem.search_messages(memory_user, keyword, limit=int(limit or 6))
            return {"count": len(items), "items": items,
                    "note": "这是你自己历史对话里的片段，可能需要与现在的实际情况核对"}

        ts.direct["remember"] = remember
        ts.direct["recall_history"] = recall_history
        ts.names.extend(["remember", "recall_history"])
        ts.schemas.append({
            "type": "function",
            "function": {
                "name": "remember",
                "description": ("把这轮对话里**以后还用得上**的信息记下来（跨会话永久保存）。"
                                "适合记：用户的偏好/习惯、做出的决定、环境事实（如集群 id、应用名）。"
                                "不要记：一次性的查询结果、密码、token。"),
                "parameters": {"type": "object", "properties": {
                    "content": {"type": "string", "description": "一句话，具体到能直接复用"},
                    "kind": {"type": "string", "enum": ["fact", "preference", "decision", "habit"]}},
                    "required": ["content"]},
            },
        })
        ts.schemas.append({
            "type": "function",
            "function": {
                "name": "recall_history",
                "description": "在这个用户过去的对话记录里按关键词搜索，用来回忆之前聊过什么、做过什么决定。",
                "parameters": {"type": "object", "properties": {
                    "keyword": {"type": "string", "description": "关键词，如应用名、事件标题"},
                    "limit": {"type": "integer", "description": "返回条数，默认 6"}},
                    "required": ["keyword"]},
            },
        })

    # 技能：模型可以按需取正文（目录已经在 system 里，正文不预先塞满上下文）
    if skills:
        names = [sk["name"] for sk in skills]

        def load_skill(name: str) -> dict:
            if name not in names:
                return {"error": "unknown_skill", "available": names}
            row = capability.get_skill(name)
            if not row:
                return {"error": "unknown_skill", "available": names}
            body = row["body"] or ""
            if len(body) > 6000:
                body = body[:6000] + "…[截断]"
            if on_skill:
                try:
                    on_skill(name)
                except Exception:                     # noqa: BLE001 - 审计失败不影响回答
                    pass
            try:                                      # 与业务工具同一条审计链
                store.log_call(tool="load_skill", action=name, perm="", risk="read",
                               args={"name": name}, dry_run=False, http_status=200,
                               duration_ms=0.0)
            except Exception:                         # noqa: BLE001
                pass
            return {"name": name, "desc": row["desc"], "body": body}

        ts.direct["load_skill"] = load_skill
        ts.names.append("load_skill")
        ts.schemas.append({
            "type": "function",
            "function": {
                "name": "load_skill",
                "description": "读取某个技能（skill）的完整正文。技能是对某类问题的处理步骤，先看执行步骤再动手。",
                "parameters": {"type": "object", "properties": {
                    "name": {"type": "string", "enum": names, "description": "技能名"}},
                    "required": ["name"]},
            },
        })
    # 工具面收窄后，模型可能发现手头没有某个域的工具（比如在组织页问部署）。
    # 给它一个显式的扩容动作，而不是让它猜或者直接答「我没有这个能力」。
    def load_tools(domain: str | None = None) -> dict:
        if domain not in DOMAIN_PREFIXES:
            return {"error": "unknown_domain", "available": sorted(DOMAIN_PREFIXES)}
        names_now = ts.set_focus(domain, expand=True)
        return {"ok": True, "domain": domain, "tools": names_now}

    ts.direct["load_tools"] = load_tools
    ts.names.append("load_tools")
    ts.schemas.append({
        "type": "function",
        "function": {
            "name": "load_tools",
            "description": "按业务域加挂工具。当前只带了本页面的工具；需要别的域（rbac/cicd/gateway）时先调它，再继续。",
            "parameters": {"type": "object", "properties": {
                "domain": {"type": "string", "enum": sorted(DOMAIN_PREFIXES),
                           "description": "要加挂的业务域"}},
                "required": ["domain"]},
        },
    })

    return ts


# ---------------- 控制面工具（incident / 审批）----------------
# 这些不是「资源 + action」的形状，直接按函数参数调；审批仍然只能由人做。

_CONTROL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "incident_list",
            "description": "列出运维事件（state=open/all 或具体状态）。事件是状态机对象。",
            "parameters": {"type": "object", "properties": {
                "state": {"type": "string", "description": "open / all / observe / plan / closed …"}}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "incident_open",
            "description": "开一个运维事件（observe 状态）。症状要写清：看到什么、影响面多大。",
            "parameters": {"type": "object", "properties": {
                "title": {"type": "string"},
                "symptom": {"type": "string"},
                "severity": {"type": "string", "enum": ["low", "medium", "high", "critical"]}},
                "required": ["title", "symptom"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "incident_advance",
            "description": ("推进事件状态：observe→hypothesize→plan→awaiting_approval→acting"
                            "→verifying→closed，任意状态可→aborted，verifying 可退回 plan。"),
            "parameters": {"type": "object", "properties": {
                "incident_id": {"type": "integer"},
                "to_state": {"type": "string"},
                "note": {"type": "string"},
                "hypothesis": {"type": "string"},
                "plan": {"type": "object"},
                "approval_id": {"type": "integer"},
                "tool_call_ids": {"type": "array", "items": {"type": "integer"}},
                "verify_result": {"type": "object"}},
                "required": ["incident_id", "to_state"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "approval_list",
            "description": "查看写操作审批队列（只读）。审批只能由人做。",
            "parameters": {"type": "object", "properties": {
                "status": {"type": "string", "description": "pending / approved / executed / rejected"}}},
        },
    },
]


def build_control_tools(user_token: str, control_api: str = "http://127.0.0.1:4125",
                        actor: str = "xiaoma") -> dict:
    from mcp_server.zebra_mcp.control_tools import ControlClient
    c = ControlClient(lambda: user_token, base=control_api)
    return {
        "incident_list": lambda state="open": c.get(f"/api/incidents?state={state}"),
        "incident_open": lambda title, symptom, severity="medium": c.post(
            "/api/incidents", {"title": title, "symptom": symptom,
                               "severity": severity, "actor": actor}),
        "incident_advance": lambda incident_id, to_state, note="", hypothesis=None, plan=None,
        approval_id=None, tool_call_ids=None, verify_result=None: c.post(
            f"/api/incidents/{incident_id}/advance",
            {"to_state": to_state, "actor": actor, "note": note,
             "hypothesis": hypothesis, "plan": plan, "approval_id": approval_id,
             "tool_call_ids": tool_call_ids, "verify_result": verify_result}),
        "approval_list": lambda status="pending": c.get(f"/api/approvals?status={status}"),
    }
