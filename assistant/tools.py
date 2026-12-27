"""把工具目录变成「模型能用 + 能执行」的工具集。

与小马的关系：loop 拿到 schemas 交给模型；模型返回 tool_call 时，loop 用 dispatch 执行。
执行走的是**调用者自己的 JWT**，所以权限天然等于这个用户，不需要额外判断。
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from mcp_server.zebra_mcp.gateway_client import GatewayClient
from mcp_server.zebra_mcp.registry import (ROOT, load_catalog, load_hints, load_verify_rules,
                                          make_tool_impl)
from mcp_server.zebra_mcp.store import Store

log = logging.getLogger(__name__)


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


DOMAIN_PREFIXES = {"rbac", "cicd", "gateway", "alert", "job"}
# 常驻工具：不属于任何业务域，收窄时必须保留（技能/记忆/控制面读工具）
ALWAYS_ON = {"load_skill", "remember", "recall_history", "load_tools",
             "incident_list", "approval_list"}

# 最小常驻集：进不去的业务工具只能靠 load_tools 按需加挂。
# 页面域认不出来时（比如首页 /home）就退到这个集合，而不是把 48 个 schema 全带上。
MINIMAL = set(ALWAYS_ON)

# 单轮工具定义的字符预算（≈ token × 3）。超了就退到最小集 + 目录，按需加挂。
# 实测：全量 4.17 万字符（≈1.4 万 tokens）、cicd 域 2.89 万、rbac 域 1.37 万。
# 定 1.2 万：整域装得下 rbac（1.37 万略超，会退最小集），cicd 必然退。
TOOL_BUDGET_CHARS = 12000

# 会话级「已加挂的工具」：工具集每轮重建，模型上一轮 load 过的工具必须记住，
# 否则每轮都要重新 load（多一次往返）。进程内字典 + TTL，重启即失效。
_SESSION_LOADS: dict[int, tuple[float, set[str]]] = {}
_LOADS_TTL = 3600.0


def _loads_key(session_id: int | None) -> int | None:
    return session_id if session_id else None


def remember_loads(session_id: int | None, names: list[str]) -> None:
    key = _loads_key(session_id)
    if key is None or not names:
        return
    import time as _t
    _, cur = _SESSION_LOADS.get(key, (_t.time(), set()))
    _SESSION_LOADS[key] = (_t.time(), cur | set(names))


def loads_for(session_id: int | None) -> set[str]:
    key = _loads_key(session_id)
    if key is None:
        return set()
    import time as _t
    hit = _SESSION_LOADS.get(key)
    if not hit:
        return set()
    ts, names = hit
    if _t.time() - ts > _LOADS_TTL:
        _SESSION_LOADS.pop(key, None)
        return set()
    return set(names)

# 页面路径 → 业务域。认不出来就给全部工具（不猜）。
# 必须跟前端 src/router/routes.tsx 的真实路由对齐：/org/* 和 /permission/* 属于 rbac，
# /publish/* 与 /infra/* 属于 cicd，/gateway/* 属于 gateway，/alerts 等属于 alert，/jobs 属于 job。
_PATH_DOMAINS = (
    ("rbac", ("/org", "/permission", "/rbac")),
    ("cicd", ("/publish", "/cicd", "/infra")),
    ("gateway", ("/gateway", "/governance/logs")),
    ("alert", ("/alerts", "/playbooks", "/mappings", "/notification")),
    ("job", ("/jobs",)),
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
    session_id: int | None = None
    # 频次统计的 actor（用户 sub）：dispatch 里按它累加，用于下一轮预装
    stat_actor: str = ""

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

    def _ensure_all(self) -> None:
        if not self._all_schemas:
            self._all_schemas = list(self.schemas)
            self._all_names = list(self.names)

    def schema_chars(self) -> int:
        import json as _json
        return len(_json.dumps(self.schemas, ensure_ascii=False))

    def respect_budget(self, max_chars: int = TOOL_BUDGET_CHARS) -> str:
        """超预算就退到最小集。返回处置方式，便于日志里看清本轮为什么只有几个工具。"""
        size = self.schema_chars()
        if size <= max_chars:
            return f"keep({size})"
        self.set_minimal()
        return f"minimal({size}>{max_chars})"

    def set_minimal(self) -> list[str]:
        """只留元工具 + 控制面读：业务工具靠 load_tools 按需加挂。

        用于「页面域认不出来」的场景（首页 /home）。原来这种情况直接给全量，
        48 个 schema 约 4.1 万字符（≈1.4 万 tokens），每轮都付这笔固定开销。
        """
        self._ensure_all()
        self._domains = set()
        keep = [sc for sc in self._all_schemas if sc["function"]["name"] in MINIMAL]
        self.schemas = keep
        self.names = [sc["function"]["name"] for sc in keep]
        return self.names

    def _short(self, schema: dict) -> str:
        """schema 的一句话简介：取描述的第一句，压到 26 字以内。"""
        desc = str(schema["function"].get("description") or "")
        head = " ".join(desc.split())          # 压掉换行与连续空白
        head = head.split("。")[0].split("；")[0]
        return (head[:26] + "…") if len(head) > 26 else head

    def catalog_block(self) -> str:
        """未加载工具的目录：名字 + 一句话。给模型「知道有什么」但不带参数定义。"""
        self._ensure_all()
        loaded = set(self.names)
        rows = [f"- {sc['function']['name']}：{self._short(sc)}"
                for sc in self._all_schemas if sc["function"]["name"] not in loaded]
        if not rows:
            return ""
        parts = ["这些工具本轮没有加载（只有目录，没有参数定义）："]
        parts.extend(rows)
        parts.append("要用其中某个：先调 load_tools(names=[\"...\"]) 或 load_tools(query=\"关键词\")，"
                     "拿到参数定义后再调用。")
        return chr(10).join(parts)

    def search(self, query: str, limit: int = 5) -> list[str]:
        """按名字/描述/动作名找工具（本地字符串匹配，不花 token）。"""
        self._ensure_all()
        q = (query or "").strip().lower()
        if not q:
            return []
        words = [w for w in q.replace("/", " ").split() if w]
        scored: list[tuple[int, str]] = []
        for sc in self._all_schemas:
            name = sc["function"]["name"]
            if name in MINIMAL:            # 常驻工具本来就在，搜出来只是噪声
                continue
            desc = str(sc["function"].get("description") or "").lower()
            score = 0
            for w in words:
                if w in name.lower():
                    score += 3
                if w in desc:
                    score += 2
            if q and q in desc:
                score += 2
            if score:
                scored.append((score, name))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [n for _, n in scored[:limit]]

    def preload_hot(self, limit: int = 3, days: int = 30) -> list[str]:
        """按历史频次预装 2-3 个工具，省掉一次 load_tools 往返。"""
        if not self.stat_actor:
            return []
        try:
            from assistant import tool_stats
            hot = tool_stats.top_tools(self.stat_actor, limit=limit, days=days)
        except Exception:                          # noqa: BLE001
            log.warning("热工具读取失败", exc_info=True)
            return []
        return self.ensure_loaded([n for n in hot if n not in MINIMAL])

    def ensure_loaded(self, names: list[str]) -> list[str]:
        """把指定工具的 schema 加挂到本轮的暴露面里（幂等）。"""
        self._ensure_all()
        want = [n for n in (names or []) if n]
        have = set(self.names)
        added: list[str] = []
        for sc in self._all_schemas:
            nm = sc["function"]["name"]
            if nm in want and nm not in have:
                self.schemas.append(sc)
                self.names.append(nm)
                have.add(nm)
                added.append(nm)
        return added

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
                    "hint": (f"该工具本轮没加载。先 load_tools(names=[\"{name}\"]) "
                             "或 load_tools(query=\"关键词\") 加挂，再调用"),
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
            # 频次统计：只记真正执行到的业务工具；元工具（load_tools 等）不进表，
            # 否则它自己会被推成「热工具」，预装就成了笑话。
            if self.stat_actor and name not in MINIMAL and not (isinstance(out, dict) and out.get("error")):
                try:
                    from assistant import tool_stats
                    tool_stats.bump(self.stat_actor, name)
                except Exception:                  # noqa: BLE001 - 统计是旁路，不能影响对话
                    log.warning("工具频次计数失败 tool=%s", name, exc_info=True)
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
                  can_invoke: Callable[[str, str, str], bool] | None = None,
                  stat_actor: str = "") -> Toolset:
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
                 session_id=session_id, stat_actor=stat_actor,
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
    def load_tools(domain: str | None = None, names: list | None = None,
                   query: str | None = None) -> dict:
        """按域 / 名字 / 关键词加挂工具。三条路任选其一。"""
        if query:
            hits = ts.search(str(query))
            if not hits:
                return {"ok": False, "error": "no_match", "query": query,
                        "hint": "换个说法再搜，或直接用 load_tools(names=[...])"}
            added = ts.ensure_loaded(hits)
            remember_loads(ts.session_id, added or hits)
            return {"ok": True, "query": query, "matched": hits, "added": added}
        if names:
            wanted = [str(n) for n in names if n]
            unknown = [n for n in wanted if n not in set(ts._all_names or ts.names)]
            added = ts.ensure_loaded(wanted)
            remember_loads(ts.session_id, added)
            out = {"ok": True, "added": added, "loaded": sorted(ts.names)}
            if unknown:
                out["unknown"] = unknown
            return out
        if domain not in DOMAIN_PREFIXES:
            return {"error": "unknown_domain", "available": sorted(DOMAIN_PREFIXES),
                    "hint": "也可以用 names=[\"工具名\"] 或 query=\"关键词\""}
        names_now = ts.set_focus(domain, expand=True)
        remember_loads(ts.session_id, [n for n in ts.names if n not in MINIMAL])
        return {"ok": True, "domain": domain, "tools": names_now}

    ts.direct["load_tools"] = load_tools
    ts.names.append("load_tools")
    ts.schemas.append({
        "type": "function",
        "function": {
            "name": "load_tools",
            "description": ("加挂工具的参数定义。默认只装了少量工具；目录里列出的工具要先 load 才能调。"
                            "三种用法任选：names=[\"cicd_k8s_pods\"] 精确加载；"
                            "query=\"pod 日志\" 关键词搜；domain=\"cicd\" 整域加挂。"),
            "parameters": {"type": "object", "properties": {
                "domain": {"type": "string", "enum": sorted(DOMAIN_PREFIXES),
                           "description": "要加挂的业务域（整域加载）"},
                "names": {"type": "array", "items": {"type": "string"},
                          "description": "要加挂的工具名，如 [\"cicd_k8s_pods\"]"},
                "query": {"type": "string",
                          "description": "关键词，按名字/描述匹配，最多命中 5 个"}}},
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

def apply_session_loads(ts: Toolset) -> list[str]:
    """把该会话之前 load 过的工具补挂回来。

    工具集每轮重建：不补的话，模型上一轮 load 过、这一轮又没加载，
    表现为「同一会话里第二轮突然调不到工具」，只能反复 load 白烧 token。
    """
    stored = loads_for(ts.session_id)
    return ts.ensure_loaded(sorted(stored)) if stored else []
