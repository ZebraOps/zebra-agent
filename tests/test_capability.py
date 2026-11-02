"""能力管理：启停要影响运行时，绑定要收窄工具集。"""
import json

from fastapi.testclient import TestClient

import assistant.api as api_mod
from assistant import capability
from assistant.tools import build_toolset

GATEWAY = "http://127.0.0.1:4121"


def test_sync_and_list(admin_token):
    capability.sync_tools()
    capability.sync_skills()
    tools = capability.list_tools()
    skills = capability.list_skills()
    assert len(tools) == 24
    assert {s["name"] for s in skills} >= {"k8s-pod-triage", "deploy-checklist"}
    assert all(t["action_count"] > 0 for t in tools)


def test_disabled_tool_disappears_from_runtime(admin_token):
    ts_before = build_toolset(GATEWAY, admin_token, subjects=["user:nobody"])
    assert "cicd_k8s" in ts_before.names

    capability.set_tool_enabled("cicd_k8s", False)
    try:
        ts_after = build_toolset(GATEWAY, admin_token, subjects=["user:nobody"])
        assert "cicd_k8s" not in ts_after.names
    finally:
        capability.set_tool_enabled("cicd_k8s", True)

    ts_back = build_toolset(GATEWAY, admin_token, subjects=["user:nobody"])
    assert "cicd_k8s" in ts_back.names


def test_binding_narrows_toolset(admin_token):
    subject = "user:binding-test"
    capability.upsert_binding(subject, "tool", "rbac_users", True)
    try:
        ts = build_toolset(GATEWAY, admin_token, subjects=[subject])
        assert set(ts.names) - {"incident_list", "approval_list"} == {"rbac_users"}
        # 控制面工具不受 tool 绑定影响（另有自己的门控）
        assert "incident_list" in ts.names
    finally:
        for b in capability.list_bindings(subject):
            capability.delete_binding(b["id"])

    ts_free = build_toolset(GATEWAY, admin_token, subjects=[subject])
    assert len(ts_free.names) > 5          # 没有绑定 → 恢复默认


def test_api_crud(admin_token):
    c = TestClient(api_mod.app)
    h = {"Authorization": f"Bearer {admin_token}"}
    assert c.get("/assistant/capabilities/tools", headers=h).status_code == 200
    assert c.get("/assistant/capabilities/skills", headers=h).status_code == 200

    r = c.post("/assistant/capabilities/bindings", headers=h,
               json={"subject": "role:运维", "kind": "tool", "target": "cicd_k8s"})
    assert r.status_code == 200
    bid = r.json()["id"]

    items = c.get("/assistant/capabilities/bindings?subject=role:运维", headers=h).json()["items"]
    assert any(b["id"] == bid for b in items)

    assert c.delete(f"/assistant/capabilities/bindings/{bid}", headers=h).status_code == 200


def test_binding_validation(admin_token):
    c = TestClient(api_mod.app)
    h = {"Authorization": f"Bearer {admin_token}"}
    r = c.post("/assistant/capabilities/bindings", headers=h,
               json={"subject": "bad-subject", "kind": "tool", "target": "x"})
    assert r.status_code == 400


def test_write_requires_perm():
    import re
    import urllib.request
    env = open("deploy/.env", encoding="utf-8").read()
    pw = re.search(r"^ZEBRA_AGENT_PASSWORD=(.+)$", env, re.M).group(1).strip()
    req = urllib.request.Request("http://127.0.0.1:4121/rbac/login/access-token",
                                 data=json.dumps({"username": "agent-mcp", "password": pw}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        token = json.load(r)["data"]["token"]
    resp = TestClient(api_mod.app).patch("/assistant/capabilities/tools/cicd_k8s",
                                         headers={"Authorization": f"Bearer {token}"},
                                         json={"enabled": False})
    assert resp.status_code == 403
