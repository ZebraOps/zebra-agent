from assistant.tools import build_toolset

GATEWAY = "http://127.0.0.1:4121"


def test_schema_shape(admin_token):
    ts = build_toolset(GATEWAY, admin_token)
    assert ts.schemas, "工具集为空"
    s = ts.schemas[0]
    assert s["type"] == "function"
    assert s["function"]["name"]
    assert s["function"]["parameters"]["required"] == ["action"]
    # 只读模式下不应出现写动作
    for schema in ts.schemas:
        enum = schema["function"]["parameters"]["properties"]["action"]["enum"]
        assert all(not a.startswith(("create", "update", "delete")) for a in enum)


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
