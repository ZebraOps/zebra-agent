from assistant.tools import build_toolset

GATEWAY = "http://127.0.0.1:4121"


def test_schema_shape(admin_token):
    ts = build_toolset(GATEWAY, admin_token)
    assert ts.schemas, "工具集为空"
    # 两种形状：资源类（带 action 枚举）与控制面类（直接命名参数）
    action_tools = [sc for sc in ts.schemas
                    if "action" in sc["function"]["parameters"].get("properties", {})]
    direct_tools = [sc for sc in ts.schemas if sc not in action_tools]
    assert action_tools and direct_tools
    assert all(sc["type"] == "function" and sc["function"]["name"] for sc in ts.schemas)
    # 资源类工具在只读模式下不应暴露写动作
    for sc in action_tools:
        enum = sc["function"]["parameters"]["properties"]["action"]["enum"]
        assert all(not a.startswith(("create", "update", "delete")) for a in enum)
    # 只读模式下：能看事件与审批，但不能开事件 / 推状态 / 审批
    names = {sc["function"]["name"] for sc in ts.schemas}
    assert {"incident_list", "approval_list"} <= names
    assert "incident_open" not in names and "incident_advance" not in names
    assert not any("decide" in n or "approve" in n for n in names)


def test_dispatch_real_read(admin_token):
    ts = build_toolset(GATEWAY, admin_token)
    r = ts.dispatch("rbac_users", {"action": "list", "query": {"page": 1, "page_size": 2}})
    assert r["http_status"] == 200
    assert r["body"]["data"]["total"] >= 1


def test_unknown_tool_is_explicit(admin_token):
    ts = build_toolset(GATEWAY, admin_token)
    r = ts.dispatch("rm_rf_everything", {})
    assert r["error"] == "unknown_tool"
    assert r["available"]


def test_unknown_action_is_rejected_before_http(admin_token):
    ts = build_toolset(GATEWAY, admin_token)
    r = ts.dispatch("rbac_users", {"action": "delete_one", "params": {"user_id": 1}})
    assert r["error"] == "unknown_action"
    assert "list" in r["available"]


def test_user_identity_is_enforced(admin_token):
    """用小权限账号的 token，应该被网关 403 —— 证明工具集用的是调用者身份。"""
    import json
    import os
    import re
    import urllib.request

    env = open("deploy/.env", encoding="utf-8").read()
    pw = re.search(r"^ZEBRA_AGENT_PASSWORD=(.+)$", env, re.M).group(1).strip()
    req = urllib.request.Request(
        f"{GATEWAY}/rbac/login/access-token",
        data=json.dumps({"username": "agent-mcp", "password": pw}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        agent_token = json.load(r)["data"]["token"]

    ts = build_toolset(GATEWAY, agent_token)
    r = ts.dispatch("rbac_roles", {"action": "list"})   # agent-mcp 没授过 /rbac/roles
    assert r["http_status"] == 403


def test_control_write_tools_need_allow_write(admin_token):
    """写门控：不允许写时，事件写工具不该出现在工具集里。"""
    ts = build_toolset(GATEWAY, admin_token, allow_write=True)
    names = {sc["function"]["name"] for sc in ts.schemas}
    assert {"incident_open", "incident_advance"} <= names   # 开了写才出现


def test_tool_exception_becomes_error_dict(admin_token):
    """一次工具炸了不能抛出去，要变成错误结果喂回模型。"""
    ts = build_toolset(GATEWAY, admin_token)
    impl = ts.impls["rbac_users"]

    def boom(**kw):
        raise RuntimeError("boom")
    boom._exposed_actions = ["list"]
    ts.impls["rbac_users"] = boom
    out = ts.dispatch("rbac_users", {"action": "list"})
    assert out["error"] == "tool_failed" and "boom" in out["detail"]
