"""ZebraOps MCP Server —— 把契约收敛出的工具暴露给 AI Agent。

设计约束（系列第 4 篇的四条边界）：
1. agent 不直连数据库 / K8s，一切动作都走网关 HTTP 接口
2. 授权由 Gateway + RBAC 决定（server 只带 token，on-behalf-of）
3. 写操作必须 dry-run → 建审批单 → 人工 approve → 才能执行，参数指纹防复用
4. 每次调用落审计：JSONL + PG 的 agent_tool_call（写操作还关联 agent_approval）

写操作默认关闭：ZEBRA_ALLOW_WRITE=1 才注册 write 动作；destructive 永不在 v1 注册。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import yaml

# 允许「作为脚本直接跑」和「作为包导入」两种方式
try:
    from .store import Store, args_digest
    from .control_tools import register_control_tools
except ImportError:                                   # 直接 python server.py 时
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from store import Store, args_digest              # type: ignore[no-redef]
    from control_tools import register_control_tools  # type: ignore[no-redef]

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
CATALOG_PATH = Path(os.environ.get("ZEBRA_CATALOG", ROOT / "tools" / "catalog.yaml"))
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
ALLOW_WRITE = os.environ.get("ZEBRA_ALLOW_WRITE", "0") == "1"
AUDIT_LOG = Path(os.environ.get("ZEBRA_AUDIT_LOG", ROOT / "logs" / "tool_calls.jsonl"))


class GatewayClient:
    """最小化网关客户端：登录、缓存 token、401 自动重登。"""

    def __init__(self, base: str, user: str, password: str, timeout: float = 30.0):
        self.base = base.rstrip("/")
        self.user = user
        self.password = password
        self._token: str | None = None
        self._http = httpx.Client(timeout=timeout)

    def login(self) -> str:
        r = self._http.post(
            f"{self.base}/rbac/login/access-token",
            json={"username": self.user, "password": self.password},
        )
        r.raise_for_status()
        data = (r.json() or {}).get("data") or {}
        token = data.get("token") or data.get("access_token")
        if not token:
            raise RuntimeError(f"登录未返回 token: {r.text[:200]}")
        self._token = token
        return token

    @property
    def token(self) -> str:
        return self._token or self.login()

    def call(self, method: str, path: str, *, params: dict, query: dict, body: Any) -> dict:
        url = path
        for k, v in (params or {}).items():
            url = url.replace("{" + k + "}", str(v))

        def _do() -> httpx.Response:
            return self._http.request(
                method, f"{self.base}{url}",
                headers={"Authorization": f"Bearer {self.token}"},
                params=query or None,
                json=body if body is not None else None,
            )

        r = _do()
        if r.status_code == 401:          # token 过期，重登一次
            self.login()
            r = _do()
        try:
            payload = r.json()
        except Exception:                                  # noqa: BLE001
            payload = {"raw": r.text[:2000]}
        return {"http_status": r.status_code, "body": payload}


def load_catalog() -> dict:
    if not CATALOG_PATH.exists():
        raise SystemExit(f"找不到工具目录 {CATALOG_PATH}，先跑 python tools/gen_catalog.py")
    return yaml.safe_load(CATALOG_PATH.read_text(encoding="utf-8"))


VERIFY_RULES = Path(os.environ.get("ZEBRA_VERIFY_RULES", ROOT / "tools" / "verify_rules.yaml"))
AUTO_VERIFY_RULES = ROOT / "tools" / "verify_rules.auto.yaml"


def load_verify_rules() -> dict[tuple[str, str], dict]:
    """写操作的验证规则：{(tool, action): rule}。没规则的写动作 = 未验证。

    手写规则（verify_rules.yaml）优先；自动生成的（verify_rules.auto.yaml）补充。
    """
    merged: dict[tuple[str, str], dict] = {}
    for path in (AUTO_VERIFY_RULES, VERIFY_RULES):   # 先 auto，后手写覆盖
        if not path.exists():
            continue
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for r in (data.get("rules") or []):
            merged[(r["tool"], r["action"])] = r
    return merged


HINTS = Path(os.environ.get("ZEBRA_HINTS", ROOT / "tools" / "schema_hints.yaml"))


def load_hints() -> dict:
    """action 的参数提示（由 tools/enrich_schema.py 从在线 API 文档抽取）。"""
    if not HINTS.exists():
        return {}
    data = yaml.safe_load(HINTS.read_text(encoding="utf-8")) or {}
    return data.get("hints") or {}


def run_verify(rule: dict, registry: dict, client: GatewayClient, params: dict) -> dict:
    """执行一条验证：按规则回查，返回 {status, detail}。"""
    then = rule.get("then") or {}
    spec = (registry.get(then.get("tool")) or {}).get(then.get("action"))
    if spec is None:
        return {"status": "unverified", "detail": f"验证动作不存在: {then}"}

    verify_params = params if then.get("params_from") == "path" else {}
    res = client.call(spec["method"], spec.get("gw_path") or spec["path"],
                      params=verify_params, query={}, body=None)
    expect = rule.get("expect") or {}
    ok = True
    reasons = []

    if "http_status" in expect and res["http_status"] != expect["http_status"]:
        ok = False
        reasons.append(f"http_status={res['http_status']} 期望 {expect['http_status']}")

    body = res.get("body") or {}
    if expect.get("must_be_non_empty"):
        target = body
        for part in str(expect.get("json_path", "")).split("."):
            if part and isinstance(target, dict):
                target = target.get(part)
        if not target:
            ok = False
            reasons.append(f"{expect.get('json_path')} 为空或不存在")

    return {"status": "verified" if ok else "failed",
            "detail": "; ".join(reasons) or "回查符合预期",
            "verify_call": {"tool": then.get("tool"), "action": then.get("action"),
                            "http_status": res["http_status"]}}



def make_tool_impl(tool: dict, client: GatewayClient, store: Store,
                   registry: dict | None = None, rules: dict | None = None,
                   hints: dict | None = None):
    """为单个工具生成实现：一个资源一个工具，动作用 action 参数选择。"""
    exposed = [
        a for a in tool["actions"]
        if a["risk"] == "read" or (ALLOW_WRITE and a["risk"] == "write")
    ]
    by_id = {a["id"]: a for a in exposed}
    if not by_id:
        return None

    def _hint(action_id: str) -> str:
        h = (hints or {}).get(f"{tool['name']}.{action_id}") or {}
        bits = []
        if h.get("query"):
            bits.append("query=" + ",".join(h["query"][:8]))
        if h.get("body_fields"):
            bits.append("body=" + ",".join(h["body_fields"][:12]))
        if h.get("body_required"):
            bits.append("必填=" + ",".join(h["body_required"]))
        return ("  [" + "; ".join(bits) + "]") if bits else ""

    action_help = "; ".join(f"{a['id']}({a['risk']}){_hint(a['id'])}" for a in exposed)

    def impl(action: str, params: dict | None = None, query: dict | None = None,
             body: dict | None = None, approval_id: int | None = None,
             dry_run: bool = False) -> dict:
        spec = by_id.get(action)
        if spec is None:
            return {"error": f"未知 action: {action}", "available": list(by_id)}

        missing = [p for p in spec["params"] if p not in (params or {})]
        if missing:
            return {"error": f"缺少路径参数: {missing}", "action": action}

        gw_path = spec.get("gw_path") or spec["path"]
        args = {"action": action, "params": params or {}, "query": query or {}, "body": body}
        approved_by = None

        # ---------- 写操作：dry-run → 建审批单 → 校验审批 ----------
        if spec["risk"] != "read":
            if dry_run:
                return {
                    "status": "dry_run",
                    "would_call": {"method": spec["method"], "path": gw_path,
                                   "params": params or {}, "query": query or {}, "body": body},
                    "note": "未执行。先不带 approval_id 调一次生成审批单，批准后带 approval_id 重调。",
                }
            if approval_id is None:
                # 执行前抓一份原状态：审批人能看到"从什么改成什么"，回滚也靠它
                pre_state = None
                if registry and params:
                    getter = (registry.get(tool["name"]) or {}).get("get_one")
                    if getter and all(p in (params or {}) for p in getter["params"]):
                        snap = client.call(getter["method"], getter.get("gw_path") or getter["path"],
                                           params=params or {}, query={}, body=None)
                        data = (snap.get("body") or {}).get("data")
                        if snap["http_status"] == 200 and isinstance(data, dict):
                            pre_state = data

                # agent 生成的审批单必须打标：origin 由发起身份决定，不看调用方自报
                aid = store.create_approval(tool=tool["name"], action=action,
                                            perm=spec["perm"], risk=spec["risk"], args=args,
                                            pre_state=pre_state,
                                            origin="agent" if str(USER).startswith("agent") else "human")
                store.log_event(event="pending_approval", tool=tool["name"], action=action,
                                perm=spec["perm"], risk=spec["risk"], args=args,
                                approval_id=aid)
                return {
                    "status": "pending_approval",
                    "approval_id": aid,
                    "how_to_approve": f"python -m zebra_mcp.approval_cli approve {aid} --by <你的名字>",
                    "next": f"批准后带 approval_id={aid} 重新调用本工具",
                }

            row = store.get_approval(int(approval_id))
            if not row:
                return {"error": f"审批单 {approval_id} 不存在"}
            if row["tool"] != tool["name"] or row["action"] != action:
                return {"error": "审批单与本次调用不匹配（tool/action 不同）"}
            if row["args_digest"] != args_digest(args):
                return {"error": "参数与审批单不一致，拒绝执行（防换参数复用审批）"}
            if row["status"] == "pending":
                return {"error": f"审批单 {approval_id} 仍在待审批状态"}
            if row["status"] != "approved":
                return {"error": f"审批单 {approval_id} 状态为 {row['status']}，不可执行"}
            approved_by = row.get("decided_by")

        # ---------- 执行 ----------
        started = time.time()
        result = client.call(spec["method"], gw_path, params=params or {},
                             query=query or {}, body=body)
        duration = (time.time() - started) * 1000
        ok = 200 <= result["http_status"] < 300

        # ---------- Verify（只有写操作需要）----------
        verify_status = "n/a"
        if spec["risk"] != "read":
            verify_status = None                      # 默认未验证 → 会进 v_unverified_writes
            rule = (rules or {}).get((tool["name"], action))
            if ok and rule and registry:
                vr = run_verify(rule, registry, client, params or {})
                verify_status = "verified" if vr["status"] == "verified" else vr["status"]
                result["_verify"] = vr
            elif ok and not rule:
                result["_verify"] = {"status": "unverified",
                                     "detail": "该写动作还没定义验证规则（tools/verify_rules.yaml）"}

        store.log_call(
            tool=tool["name"], action=action, perm=spec["perm"], risk=spec["risk"],
            args=args, dry_run=dry_run, http_status=result["http_status"],
            duration_ms=duration, approved_by=approved_by,
            approval_id=approval_id if spec["risk"] != "read" else None,
            verify_status=verify_status,
            error=None if ok else json.dumps(result["body"], ensure_ascii=False)[:500],
        )

        if spec["risk"] != "read" and approval_id is not None:
            store.mark_executed(int(approval_id), ok=ok, result=result["body"],
                                error=None if ok else "upstream_non_2xx")
        return result

    impl.__doc__ = (f"{tool['service']} · {tool['resource']}；风险上限 {tool['risk_max']}。"
                    f"可用 action：{action_help}")
    impl._action_help = action_help          # FastMCP 用显式 description，这里传出去
    impl.__name__ = tool["name"]
    return impl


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

    print(f"[zebra-mcp] 已注册 {registered} 个工具 · 网关 {GATEWAY} · "
          f"写操作={'开' if ALLOW_WRITE else '关'} · "
          f"审计={'PG+JSONL' if store.available else 'JSONL'}",
          file=sys.stderr, flush=True)
    return mcp


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
