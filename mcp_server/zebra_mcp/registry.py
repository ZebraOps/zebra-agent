"""工具目录 / 验证规则 / 工具实现工厂 —— 与传输层（stdio / http）无关。

从 server.py 抽出，供两条前端共用：
- MCP server（Hermes 等外部 harness，stdio）
- 小马（平台内置助手，进程内直接调 impl）
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import yaml

try:
    from .gateway_client import GatewayClient
    from .store import Store, args_digest
except ImportError:                                   # 直接作为脚本 / 单文件导入
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from gateway_client import GatewayClient           # type: ignore[no-redef]
    from store import Store, args_digest               # type: ignore[no-redef]

ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = Path(os.environ.get("ZEBRA_CATALOG", ROOT / "tools" / "catalog.yaml"))
VERIFY_RULES = Path(os.environ.get("ZEBRA_VERIFY_RULES", ROOT / "tools" / "verify_rules.yaml"))
AUTO_VERIFY_RULES = ROOT / "tools" / "verify_rules.auto.yaml"
GENERATED_VERIFY_RULES = ROOT / "tools" / "verify_rules.generated.yaml"
HINTS = Path(os.environ.get("ZEBRA_HINTS", ROOT / "tools" / "schema_hints.yaml"))
ALLOW_WRITE = os.environ.get("ZEBRA_ALLOW_WRITE", "0") == "1"
USER = os.environ.get("ZEBRA_USER", "admin")


def load_catalog(path=None) -> dict:
    target = Path(path) if path else CATALOG_PATH
    if not target.exists():
        raise SystemExit(f"找不到工具目录 {target}，先跑 python tools/gen_catalog.py")
    return yaml.safe_load(target.read_text(encoding="utf-8"))



def load_verify_rules() -> dict[tuple[str, str], dict]:
    """写操作的验证规则：{(tool, action): rule}。没规则的写动作 = 未验证。

    手写规则（verify_rules.yaml）优先；自动生成的（verify_rules.auto.yaml）补充。
    """
    merged: dict[tuple[str, str], dict] = {}
    for path in (AUTO_VERIFY_RULES, GENERATED_VERIFY_RULES, VERIFY_RULES):   # 后写覆盖前写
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


def verify_with_retry(rule: dict, registry: dict, client: GatewayClient, params: dict,
                      request_body: dict | None = None, result_body: dict | None = None,
                      request_query: dict | None = None) -> dict:
    """按规则验证，必要时重试。

    为什么需要：k8s 删 Pod、滚动重启都是**异步**的，接口返回 200 时对象可能还在 Terminating。
    只查一次会把「正在生效」误判成「失败」。
    """
    retry = rule.get("retry") or {}
    deadline = time.time() + float(retry.get("seconds") or 0)
    interval = float(retry.get("interval") or 2)
    while True:
        vr = run_verify(rule, registry, client, params, request_body=request_body,
                        result_body=result_body, request_query=request_query)
        if vr["status"] == "verified" or time.time() >= deadline:
            if vr["status"] != "verified" and deadline:
                vr["detail"] = f"{vr.get('detail')}（已重试到 {retry.get('seconds')}s 上限）"
            return vr
        time.sleep(min(interval, max(0.0, deadline - time.time())))


def run_verify(rule: dict, registry: dict, client: GatewayClient, params: dict,
               request_body: dict | None = None, result_body: dict | None = None,
               request_query: dict | None = None) -> dict:
    """执行一条验证：按规则回查，返回 {status, detail}。

    expect 支持：
      http_status: 200                  —— 回查的 HTTP 状态码
      body_code: 404                    —— 回查体里 code 字段。CICD 服务的「不存在」走
                                           HTTP 200 + body.code=404，只看 http_status 的
                                           删除类规则在这类服务上永远不可能通过
      json_path + equals                —— 回查结果里某字段固定等于某值
      json_path + equals_from_body      —— 回查结果里某字段等于**这次请求体**里的同名值
                                           （写操作最常用的写法：写入什么就验证什么）
                                           可写字符串（与 json_path 同名）或 {json_path: 字段名}
      must_be_non_empty + json_path     —— 非空
      list_path + list_field + from_body
                                        —— 创建类：回查列表里必须出现刚创建的那条
    """
    then = rule.get("then") or {}
    spec = (registry.get(then.get("tool")) or {}).get(then.get("action"))
    if spec is None:
        return {"status": "unverified", "detail": f"验证动作不存在: {then}"}

    # 回查动作的路径参数来源：
    #   path —— 沿用写动作的路径参数（最常见：PUT /roles/{role_id} → GET /roles/{role_id}）
    #   body —— 从**写入请求体**里取（绑定类：POST /user-organizations/ 的 user_id 在 body，
    #           但读接口是 GET /user-organizations/user/{user_id}，路径参数完全不同源）
    # params_map 可显式改名：{回查参数名: 请求体字段名}
    from_src = then.get("params_from")
    verify_params: dict = {}
    if from_src == "path":
        verify_params = dict(params or {})
    elif from_src == "body":
        spec_params = spec.get("params") or []
        body_src = request_body or {}
        verify_params = {k: body_src[k] for k in spec_params if k in body_src}
    for dst, src in (then.get("params_map") or {}).items():
        val = (params or {}).get(src)
        if val in (None, None):
            val = (request_body or {}).get(src)
        if val is not None:
            verify_params[dst] = val
    verify_query: dict = {}
    if then.get("query_from_params"):
        # 参数可能在路径里，也可能在原始请求的 query 里（如 namespace）
        for k in then["query_from_params"]:
            v = (params or {}).get(k) or (request_query or {}).get(k)
            if v not in (None, ""):
                verify_query[k] = v
    # 创建类常用：用「刚创建返回的 id」去回查（列表形状未知时也能精确验证）
    if then.get("id_from_result"):
        created_id = None
        cur = result_body
        for part in str(then.get("id_path") or "data.id").split("."):
            if isinstance(cur, dict):
                cur = cur.get(part)
            else:
                cur = None
                break
        created_id = cur
        if created_id is None:
            return {"status": "failed", "detail": "创建结果里没有 id，无法回查"}
        key = (spec.get("params") or ["id"])[0]
        verify_params = {key: created_id}
    res = client.call(spec["method"], spec.get("gw_path") or spec["path"],
                      params=verify_params, query=verify_query, body=None)
    expect = rule.get("expect") or {}
    ok = True
    reasons = []

    if "http_status" in expect and res["http_status"] != expect["http_status"]:
        ok = False
        reasons.append(f"http_status={res['http_status']} 期望 {expect['http_status']}")

    resp_body = res.get("body") or {}

    if "body_code" in expect:
        actual = resp_body.get("code")
        if actual != expect["body_code"]:
            ok = False
            reasons.append(f"body.code={actual} 期望 {expect['body_code']}")
    def _dig(obj, path):
        target = obj
        for part in str(path or "").split("."):
            if part and isinstance(target, dict):
                target = target.get(part)
            else:
                return None
        return target

    if expect.get("equals_from_result_id"):
        cur = result_body
        for part in str(expect.get("equals_from_result_id")).split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        got = _dig(resp_body, expect.get("json_path") or "data.id")
        if got != cur:
            ok = False
            reasons.append(f"{expect.get('json_path')}={got!r} 与创建返回的 id {cur!r} 不一致")

    if "recent_within_seconds" in expect:
        raw = _dig(resp_body, expect.get("json_path") or "")
        try:
            if isinstance(raw, (int, float)):
                age = time.time() - float(raw)
            else:
                text = str(raw).replace("Z", "+00:00")
                from datetime import datetime, timezone
                try:
                    dt = datetime.fromisoformat(text)
                except ValueError:
                    dt = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                age = (datetime.now(timezone.utc) - dt).total_seconds()
            if abs(age) > expect["recent_within_seconds"]:
                ok = False
                reasons.append(f"{expect.get('json_path')}={raw!r} 距今 {age:.0f}s，超过 {expect['recent_within_seconds']}s")
        except Exception as exc:                          # noqa: BLE001
            ok = False
            reasons.append(f"{expect.get('json_path')} 时间解析失败：{exc}")

    if expect.get("json_path") and "equals" in expect:
        got = _dig(resp_body, expect["json_path"])
        if got != expect["equals"]:
            ok = False
            reasons.append(f"{expect['json_path']}={got!r} 期望 {expect['equals']!r}")

    efb = expect.get("equals_from_body") or {}
    if isinstance(efb, str):            # 简写：字段名与上面 json_path 同名
        efb = {expect.get("json_path"): efb}
    for path, field in efb.items():
        want = (request_body or {}).get(field)
        got = _dig(resp_body, path)
        if got != want:
            ok = False
            reasons.append(f"{path}={got!r} 期望写入值 {want!r}")

    # 更新类（列表里没有单条查询接口时）：在回查列表里按名字定位到那条，
    # 再逐字段比对「写入值 == 回查值」。k8s HPA 就是这种：只有列表接口，
    # 但列表里带 min_replicas / max_replicas，能真正验证「改的值生效了」。
    spec = expect.get("list_item_equals_from_body")
    if spec:
        items = _dig(resp_body, spec.get("list_path") or "data")
        match_field = spec.get("match_field")
        match_val = (params or {}).get(spec.get("match_from_param") or match_field)
        if match_val is None:
            match_val = (request_body or {}).get(spec.get("match_from_body") or match_field)
        item = None
        if isinstance(items, list):
            item = next((it for it in items
                         if isinstance(it, dict) and str(it.get(match_field)) == str(match_val)), None)
        if item is None:
            ok = False
            reasons.append(f"{spec.get('list_path')} 里找不到 {match_field}={match_val!r}")
        else:
            for field in spec.get("fields") or []:
                want = (request_body or {}).get(field)
                if want is None:
                    continue
                if str(item.get(field)) != str(want):
                    ok = False
                    reasons.append(f"{match_field}={match_val} 的 {field}={item.get(field)!r} 期望 {want!r}")

    # 解绑类（请求体是 JSON 数组）：解绑后回查列表里**不该再出现**这些 id
    if expect.get("list_not_contains_any_from_body_list"):
        spec = expect["list_not_contains_any_from_body_list"]
        items = _dig(resp_body, spec.get("list_path") or "data")
        gone = request_body if isinstance(request_body, list) else []
        field = spec.get("list_field")
        if field:
            got = {str(it.get(field)) for it in items if isinstance(it, dict)} if isinstance(items, list) else set()
        else:
            got = {str(it) for it in items} if isinstance(items, list) else set()
        still = [str(i) for i in gone if str(i) in got]
        if not gone:
            ok = False
            reasons.append("请求体为空数组，无法验证解绑")
        elif still:
            ok = False
            reasons.append(f"解绑后仍存在 {', '.join(still[:5])}")

    # 绑定类（请求体就是一个 JSON 数组）：RBAC 的角色绑定接口 body 直接是 [1,2,3]，
    # 没有字段名可写，所以单独一种断言：body 里每个 id 都必须在回查列表里出现
    if expect.get("list_contains_any_from_body_list"):
        spec = expect["list_contains_any_from_body_list"]
        items = _dig(resp_body, spec.get("list_path") or "data")
        want = request_body if isinstance(request_body, list) else []
        field = spec.get("list_field")
        if field:
            got = {str(it.get(field)) for it in items if isinstance(it, dict)} if isinstance(items, list) else set()
        else:
            got = {str(it) for it in items} if isinstance(items, list) else set()
        missing = [str(i) for i in want if str(i) not in got]
        if not want:
            ok = False
            reasons.append("请求体为空数组，无法验证绑定")
        elif missing:
            ok = False
            reasons.append(f"回查列表缺少 {', '.join(missing[:5])}")

    # 绑定类：请求体传的是 id 列表（如 role 的 repo_ids），回查列表必须**全部**包含
    # 只比 path 参数不够用——分配类接口的 id 在 body 里，不在路径里。
    spec = expect.get("list_contains_any_from_body")
    if spec:
        items = _dig(resp_body, spec.get("list_path") or "data")
        want_ids = (request_body or {}).get(spec.get("body_field") or "")
        if not isinstance(items, list) or not isinstance(want_ids, list):
            ok = False
            reasons.append(f"{spec.get('list_path')} 或请求体 {spec.get('body_field')} 不是列表")
        else:
            field = spec.get("list_field")
            # list_field 为空表示列表里就是标量（如 {"data": {"repo_ids": [283]}}），直接比元素本身
            if field:
                got_ids = {str(it.get(field)) for it in items if isinstance(it, dict)}
            else:
                got_ids = {str(it) for it in items}
            missing = [str(i) for i in want_ids if str(i) not in got_ids]
            if missing:
                ok = False
                reasons.append(f"回查列表缺少 {field}：{missing}")

    # 创建类：回查列表里必须出现这个名字（等于请求体里的某字段）
    lp = expect.get("list_path")
    if lp:
        items = _dig(resp_body, lp)
        if not isinstance(items, list):
            ok = False
            reasons.append(f"{lp} 不是列表（拿到 {type(items).__name__}）")
        else:
            field = expect.get("list_field")
            want = (request_body or {}).get(expect.get("from_body") or "")
            hit = any(isinstance(it, dict) and it.get(field) == want for it in items)
            if not hit:
                ok = False
                reasons.append(f"{lp} 里找不到 {field}={want!r}")

    # 绑定类：回查子列表，必须出现/不再出现路径参数里的那个 id
    for key, want_present in (("list_contains_from_params", True),
                              ("list_not_contains_from_params", False)):
        spec = expect.get(key)
        if not spec:
            continue
        items = _dig(resp_body, spec.get("list_path") or "data")
        # 解绑后详情里的 repos 是 null（不是 []）。要求「不包含」时 null 就是空，
        # 判失败会让正确的解绑永远无法通过
        if items is None and not want_present:
            items = []
        if not isinstance(items, list):
            ok = False
            reasons.append(f"{spec.get('list_path')} 不是列表")
            continue
        field = spec.get("list_field")
        want = (params or {}).get(spec.get("param") or "")
        try:
            want_cmp = int(want) if str(want).isdigit() else want
        except Exception:                                 # noqa: BLE001
            want_cmp = want
        found = any(isinstance(it, dict) and (it.get(field) == want_cmp or str(it.get(field)) == str(want))
                    for it in items)
        if found != want_present:
            ok = False
            reasons.append(f"{field}={want!r} {'不在' if want_present else '仍出现在'}列表里")

    if expect.get("must_be_non_empty"):
        target = resp_body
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



def _origin_of(actor: str | None) -> str:
    """机器身份优先：agent-* / xiaoma-* 都算 agent。不看与本请求无关的环境变量。"""
    a = (actor or "").lower()
    return "agent" if a.startswith(("agent", "xiaoma", "mcp")) else "human"


def make_tool_impl(tool: dict, client: GatewayClient, store: Store,
                   registry: dict | None = None, rules: dict | None = None,
                   hints: dict | None = None, allow_write: bool | None = None,
                   can_invoke: Callable[[str, str, str], bool] | None = None):
    """为单个工具生成实现：一个资源一个工具，动作用 action 参数选择。

    can_invoke(perm, method, path)：调用方权限预检。给了就在**建审批单之前**先拦一道，
    免得为一个永远执行不了的写操作生成审批单、还让人白点一次「批准」。
    """
    # allow_write 显式给定时以它为准（小马按调用方决定），否则退回环境变量（MCP server）
    can_write = ALLOW_WRITE if allow_write is None else allow_write
    exposed = [
        a for a in tool["actions"]
        if a["risk"] == "read" or (can_write and a["risk"] == "write")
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
            # 先问一句「这个账号能不能做这件事」，不能就到此为止：
            # 不建审批单、不给前端弹卡，直接把权限不足回给模型，它会如实告诉用户。
            if not dry_run and can_invoke is not None and not can_invoke(spec["perm"], spec["method"], spec["path"]):
                return {
                    "error": "forbidden",
                    "perm": spec["perm"],
                    "tool": tool["name"],
                    "action": action,
                    "detail": f"当前账号缺少 {spec['perm']}，这是写操作，需要管理员在角色里授权",
                }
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
                    # 用哪个动作抓现值：update_one_2 → get_one_2，update_one → get_one，delete_one → get_one
                    acts = registry.get(tool["name"]) or {}
                    suffix = action.split("_", 1)[1] if "_" in action else action
                    getter = acts.get(f"get_{suffix}") or acts.get("get_one")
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
                                            origin=_origin_of(getattr(store, "actor", None)))
                store.log_event(event="pending_approval", tool=tool["name"], action=action,
                                perm=spec["perm"], risk=spec["risk"], args=args,
                                approval_id=aid)
                return {
                    "status": "pending_approval",
                    "approval_id": aid,
                    # 把「批准后到底会发什么请求」和「改之前是什么样」原样给模型，
                    # 它才能在确认卡里引用真实依据。少了这两项，模型会自己编"已预览过"。
                    "would_call": {"method": spec["method"], "path": gw_path,
                                   "params": params or {}, "query": query or {},
                                   "body": body},
                    "pre_state": pre_state,
                    "note": "尚未执行。以下字段是批准后会发出的请求原文。",
                    "how_to_approve": f"用户在「小马」对话框的确认卡里点「批准并执行」（也可到审批中心，或 python -m zebra_mcp.approval_cli approve {aid} --by <名字>）",
                    "next": f"批准会自动带着 approval_id={aid} 重新调用，你不用再问一遍；驳回就作废这一单",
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

        is_write = spec["risk"] != "read"

        # ---------- 写操作：先记 in-flight，再执行 ----------
        # HTTP 和 PG 没法真原子。能做到的是：执行前一定先留下「我要写」的证据，
        # 万一执行到一半挂了，数据库里仍有 inflight 行能对上账，而不是凭空消失。
        call_id = None
        if is_write:
            try:
                call_id = store.begin_call(tool=tool["name"], action=action, perm=spec["perm"],
                                           risk=spec["risk"], args=args,
                                           approved_by=approved_by, approval_id=approval_id)
            except Exception as exc:                  # noqa: BLE001
                # 记账不可用就不执行写：宁可拒绝，也不要做出无迹可查的变更
                return {"error": "audit_unavailable",
                        "detail": f"记账不可用，已拒绝执行写操作：{exc}"}

        started = time.time()
        try:
            result = client.call(spec["method"], gw_path, params=params or {},
                                 query=query or {}, body=body)
        except Exception as exc:                      # noqa: BLE001 - 网络层异常也要落账
            if call_id is not None:
                try:
                    store.finish_call(call_id, http_status=None, result=None,
                                      error=f"{type(exc).__name__}: {exc}"[:500],
                                      exec_state="unknown")
                except Exception:                     # noqa: BLE001
                    pass
            return {"error": "upstream_failed", "detail": f"{type(exc).__name__}: {exc}",
                    "note": "写入结果未知，已记为 exec_state=unknown，请人工核对"}
        duration = (time.time() - started) * 1000
        ok = 200 <= result["http_status"] < 300

        # ---------- Verify（只有写操作需要）----------
        verify_status = "n/a"
        if is_write:
            verify_status = None                      # 默认未验证 → 会进 v_unverified_writes
            rule = (rules or {}).get((tool["name"], action))
            if ok and rule and registry:
                try:
                    vr = verify_with_retry(rule, registry, client, params or {}, request_body=body,
                                           result_body=result.get("body"), request_query=query or {})
                    verify_status = "verified" if vr["status"] == "verified" else vr["status"]
                    result["_verify"] = vr
                except Exception as exc:              # noqa: BLE001
                    # 验证本身炸了不能吞掉写记录：写已经生效，这里如实标 verify_error
                    verify_status = "verify_error"
                    result["_verify"] = {"status": "verify_error",
                                         "detail": f"{type(exc).__name__}: {exc}"}
            elif ok and not rule:
                result["_verify"] = {"status": "unverified",
                                     "detail": "该写动作还没定义验证规则（tools/verify_rules.yaml）"}

        err_text = None if ok else json.dumps(result["body"], ensure_ascii=False)[:500]

        if is_write and call_id is not None:
            try:
                store.finish_call(call_id, http_status=result["http_status"],
                                  result=result["body"], error=err_text,
                                  duration_ms=duration, verify_status=verify_status,
                                  exec_state="done" if ok else "failed")
            except Exception as exc:                  # noqa: BLE001
                result["_audit_warning"] = f"写已执行但补记结果失败：{exc}；行 {call_id} 仍为 inflight"
            # 写完就按事实推进关联事件：awaiting_approval → acting → verifying → closed。
            # 放在这里而不是让调用方记得调 /auto-advance —— 漏调的代价是事件永远停在
            # 「等待审批」，而实际早就执行完了。
            if approval_id:
                try:
                    from .incidents import advance_for_approval
                    adv = advance_for_approval(store, approval_id, actor=approved_by or "agent")
                    result["_incident"] = adv
                except Exception as exc:              # noqa: BLE001
                    # 事件推进失败不影响写结果，但要在返回里留痕
                    result["_incident"] = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
        else:
            store.log_call(
                tool=tool["name"], action=action, perm=spec["perm"], risk=spec["risk"],
                args=args, dry_run=dry_run, http_status=result["http_status"],
                duration_ms=duration, approved_by=approved_by,
                approval_id=None, verify_status=verify_status, error=err_text,
            )

        if is_write and approval_id is not None:
            try:
                store.mark_executed(int(approval_id), ok=ok, result=result["body"],
                                    error=None if ok else "upstream_non_2xx")
            except Exception as exc:                  # noqa: BLE001
                result["_audit_warning"] = f"审批单 {approval_id} 状态未更新：{exc}"
        return result

    impl.__doc__ = (f"{tool['service']} · {tool['resource']}；风险上限 {tool['risk_max']}。"
                    f"可用 action：{action_help}")
    impl._action_help = action_help          # FastMCP 用显式 description，这里传出去
    impl.__name__ = tool["name"]
    return impl
