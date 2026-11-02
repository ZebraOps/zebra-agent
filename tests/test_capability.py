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
    catalog_tools = [t for t in tools if t["source"] == "catalog"]
    assert len(catalog_tools) == 24          # 手工登记的工具另算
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


# ---------------- 手动新增 ----------------
def test_tools_have_chinese_description():
    capability.sync_tools()
    tools = {t["name"]: t for t in capability.list_tools()}
    assert tools["cicd_k8s"]["title_zh"] == "Kubernetes 集群"
    assert "Pod" in tools["cicd_k8s"]["descr_zh"]
    # 24 个 catalog 工具都应该有中文名
    missing = [n for n, t in tools.items() if t["source"] == "catalog" and not t["title_zh"]]
    assert not missing, f"缺中文说明：{missing}"


def test_manual_tool_registration(admin_token):
    capability.add_manual_tool(name="demo_users_count", service="rbac", method="GET",
                               gw_path="/rbac/users", perm="rbac:users:list",
                               risk="read", title_zh="演示：用户数", descr_zh="手工登记的工具示例")
    try:
        row = [t for t in capability.list_tools() if t["name"] == "demo_users_count"][0]
        assert row["source"] == "manual" and row["title_zh"] == "演示：用户数"

        ts = build_toolset(GATEWAY, admin_token, subjects=["user:nobody"])
        assert "demo_users_count" in ts.names
        out = ts.dispatch("demo_users_count", {"action": "call", "query": {"page": 1}})
        assert out["http_status"] == 200
    finally:
        with capability._conn() as c, c.cursor() as cur:
            cur.execute("DELETE FROM agent_tool WHERE name = 'demo_users_count'")


def test_manual_tool_rejects_dangerous_input():
    import pytest
    with pytest.raises(ValueError):
        capability.add_manual_tool(name="Bad Name!", service="x", method="GET", gw_path="/x")
    with pytest.raises(ValueError):
        capability.add_manual_tool(name="ok_name", service="x", method="GET",
                                   gw_path="/x", perm="", risk="destructive")
    with pytest.raises(ValueError):
        capability.add_manual_tool(name="ok_name", service="x", method="GET", gw_path="x")


def test_create_skill_writes_file_and_registers():
    import shutil
    path = capability.create_skill(name="demo-skill", desc="演示技能：验证页面新增能落盘",
                                   body="## 步骤\n1. 做一件事\n2. 汇报结果")
    try:
        assert path.exists()
        text = path.read_text(encoding="utf-8")
        assert "name: demo-skill" in text and "演示技能" in text
        names = [s["name"] for s in capability.list_skills()]
        assert "demo-skill" in names
    finally:
        shutil.rmtree(path.parent, ignore_errors=True)
        with capability._conn() as c, c.cursor() as cur:
            cur.execute("DELETE FROM agent_skill WHERE name = 'demo-skill'")
