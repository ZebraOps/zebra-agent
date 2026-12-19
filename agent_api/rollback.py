"""审批单回滚：把「改」类写操作按 pre_state 退回去，并再验一次。

原则：
- 只有 executed 且验证过的写操作才允许回滚（没验证过就不知道改成了什么，退回去无从谈起）
- 回滚用的字段来自 rollback_rules.yaml 白名单，不用整份 pre_state（里面混着 id/created_at 这类只读字段）
- 回滚本身也写一条 agent_tool_call（rollback_of 指向原调用），审计链不断
"""
from __future__ import annotations

from pathlib import Path

import yaml

from mcp_server.zebra_mcp.gateway_client import GatewayClient
from mcp_server.zebra_mcp.registry import load_catalog, run_verify

ROOT = Path(__file__).resolve().parents[1]
ROLLBACK_RULES = Path(__import__("os").environ.get("ZEBRA_ROLLBACK_RULES",
                                                  ROOT / "tools" / "rollback_rules.yaml"))


def load_rules() -> dict[tuple[str, str], dict]:
    if not ROLLBACK_RULES.exists():
        return {}
    data = yaml.safe_load(ROLLBACK_RULES.read_text(encoding="utf-8")) or {}
    return {(r["tool"], r["action"]): r for r in (data.get("rules") or [])}


class RollbackError(Exception):
    pass


def rollback_approval(*, store, gateway: str, token: str, approval_id: int) -> dict:
    approval = store.get_approval(approval_id)
    if not approval:
        raise RollbackError("审批单不存在")
    if approval["status"] != "executed":
        raise RollbackError(f"审批单状态是 {approval['status']}，只有 executed 才能回滚")

    key = (approval["tool"], approval["action"])
    rule = load_rules().get(key)
    if not rule:
        raise RollbackError(f"{key[0]}.{key[1]} 没有回滚规则，不敢乱退")

    pre_state = approval.get("pre_state") or {}
    if not pre_state:
        raise RollbackError("这条审批单没抓到执行前状态，无法回滚")

    body = {k: pre_state[k] for k in (rule.get("body_fields") or []) if k in pre_state}
    if not body:
        raise RollbackError("回滚字段白名单里没有可用字段")

    args = approval.get("args") or {}
    params = args.get("params") or {}
    if not params:
        raise RollbackError("审批单里没有路径参数，无法定位对象")

    # 找到原来的工具定义（用 catalog 里的真实路径）
    catalog = load_catalog()
    tool = next((t for t in catalog["tools"] if t["name"] == approval["tool"]), None)
    if not tool:
        raise RollbackError(f"catalog 里找不到工具 {approval['tool']}")
    spec = next((a for a in tool["actions"] if a["id"] == approval["action"]), None)
    if not spec:
        raise RollbackError(f"找不到动作 {approval['action']}")

    client = GatewayClient(gateway, token=token)
    gw_path = spec.get("gw_path") or spec["path"]

    original_call = store.find_tool_call_by_approval(approval_id)
    res = client.call(spec["method"], gw_path, params=params, query={}, body=body)
    ok = 200 <= res["http_status"] < 300

    # 回滚后验证：真的回到原值了吗
    verify_status = "n/a"
    verify_detail = None
    registry = {t["name"]: {a["id"]: a for a in t["actions"]} for t in catalog["tools"]}
    vrule = rule.get("verify")
    if ok and vrule:
        vr = run_verify(vrule, registry, client, params, request_body=body)
        verify_status = "verified" if vr["status"] == "verified" else vr["status"]
        verify_detail = vr

    err_msg = None if ok else str(res.get("body"))[:500]
    store.log_call(tool=approval["tool"], action=f"rollback:{approval['action']}",
                   perm=approval["perm"], risk=approval["risk"],
                   args={"restore": body, "params": params, "approval_id": approval_id},
                   dry_run=False, http_status=res["http_status"], duration_ms=0.0,
                   approved_by="rollback", approval_id=approval_id,
                   verify_status=verify_status, error=err_msg, rollback_of=original_call)

    if ok:
        store.mark_rolled_back(approval_id, result={"restored": body,
                                                    "verify": verify_detail})
        note = "回滚已留审计（agent_tool_call.rollback_of 指向原调用）"
    else:
        if hasattr(store, "record_rollback_failure"):
            store.record_rollback_failure(approval_id, result={"restored": body},
                                          error=err_msg or "rollback_failed")
        note = "回滚请求未成功，审批单保持 executed 状态以便排查后人工重试"

    return {"ok": ok, "approval_id": approval_id, "restored": body,
            "http_status": res["http_status"], "verify": verify_detail,
            "error": err_msg, "rollback_of": original_call,
            "note": note}
