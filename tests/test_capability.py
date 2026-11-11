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
    assert len(catalog_tools) >= 24          # 手工登记的工具另算；接口增加时工具会变多
    assert {s["name"] for s in skills} >= {"k8s-pod-triage", "deploy-checklist"}
    assert all(t["action_count"] > 0 for t in tools)


def test_disabled_tool_disappears_from_runtime(admin_token):
    ts_before = build_toolset(GATEWAY, admin_token, subjects=["user:nobody"])
    assert "cicd_k8s_configmaps" in ts_before.names

    capability.set_tool_enabled("cicd_k8s_configmaps", False)
    try:
        ts_after = build_toolset(GATEWAY, admin_token, subjects=["user:nobody"])
        assert "cicd_k8s_configmaps" not in ts_after.names
    finally:
        capability.set_tool_enabled("cicd_k8s_configmaps", True)

    ts_back = build_toolset(GATEWAY, admin_token, subjects=["user:nobody"])
    assert "cicd_k8s_configmaps" in ts_back.names


def test_binding_narrows_toolset(admin_token):
    subject = "user:binding-test"
    capability.upsert_binding(subject, "tool", "rbac_users", True)
    try:
        ts = build_toolset(GATEWAY, admin_token, subjects=[subject])
        # load_tools 是工具面扩容用的常驻元工具，不属于任何业务域，不参与能力裁剪
        assert set(ts.names) - {"incident_list", "approval_list", "load_tools"} == {"rbac_users"}
        # 控制面工具不受 tool 绑定影响（另有自己的门控）
        assert "incident_list" in ts.names
        # 扩容也只从「已授权集合」里取，不能借 load_tools 绕过能力绑定
        ts.set_focus("rbac", expand=True)
        assert "rbac_users" in ts.names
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
               json={"subject": "role:运维", "kind": "tool", "target": "cicd_k8s_configmaps"})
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
    resp = TestClient(api_mod.app).patch("/assistant/capabilities/tools/cicd_k8s_configmaps",
                                         headers={"Authorization": f"Bearer {token}"},
                                         json={"enabled": False})
    assert resp.status_code == 403


# ---------------- 手动新增 ----------------
def test_tools_have_chinese_description():
    capability.sync_tools()
    tools = {t["name"]: t for t in capability.list_tools()}
    assert tools["cicd_k8s_configmaps"]["title_zh"] == "配置字典"
    assert "ConfigMap" in tools["cicd_k8s_configmaps"]["descr_zh"]
    # 每个 catalog 工具都应该有中文名（工具数会随接口增长，不钉死）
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


def test_skill_history_and_rollback(admin_token):
    """每次保存留快照，可回退到任意一次。"""
    capability.create_skill(name="hist-skill", desc="历史测试", body="v1 正文")
    try:
        capability.update_skill("hist-skill", body="v2 正文")
        capability.update_skill("hist-skill", body="v3 正文")
        hist = capability.list_skill_history("hist-skill")
        assert len(hist) >= 3, hist
        assert hist[0]["action"] in ("save", "create")

        # 回退到最早那条（v1）
        oldest = hist[-1]
        capability.rollback_skill("hist-skill", oldest["id"])
        row = capability.get_skill("hist-skill")
        assert row["body"] == "v1 正文"

        # 回退本身也留痕
        assert capability.list_skill_history("hist-skill")[0]["action"] == "rollback"
    finally:
        with capability._conn() as c, c.cursor() as cur:
            cur.execute("DELETE FROM agent_skill WHERE name = 'hist-skill'")
            cur.execute("DELETE FROM agent_skill_history WHERE name = 'hist-skill'")


def test_skill_history_api(admin_token):
    from fastapi.testclient import TestClient
    import assistant.api as api_mod
    c = TestClient(api_mod.app)
    h = {"Authorization": f"Bearer {admin_token}"}
    capability.create_skill(name="api-hist", desc="接口历史", body="第一版")
    try:
        capability.update_skill("api-hist", body="第二版")
        items = c.get("/assistant/capabilities/skills/api-hist/history", headers=h).json()["items"]
        assert len(items) >= 2
        target = items[-1]["id"]
        assert c.post(f"/assistant/capabilities/skills/api-hist/history/{target}/rollback",
                      headers=h).status_code == 200
        assert capability.get_skill("api-hist")["body"] == "第一版"
    finally:
        with capability._conn() as c2, c2.cursor() as cur:
            cur.execute("DELETE FROM agent_skill WHERE name = 'api-hist'")
            cur.execute("DELETE FROM agent_skill_history WHERE name = 'api-hist'")


def test_skills_into_prompt_and_load_tool(admin_token):
    """技能真正生效：目录进 system、按问题预载、load_skill 可读正文、留审计。"""
    from assistant.context import build_messages
    from assistant.tools import build_toolset

    skills = capability.visible_skills([])
    names = [s["name"] for s in skills]
    assert "k8s-pod-triage" in names

    picked = capability.pick_skills("这个 pod 一直 CrashLoopBackOff 怎么排查", skills)
    assert picked and picked[0]["name"] == "k8s-pod-triage", [p["name"] for p in picked]
    assert capability.pick_skills("今天天气怎么样", skills) == []

    body = capability.get_skill("k8s-pod-triage")["body"]
    msgs = build_messages("", {"path": "/agent"}, [], "pod 重启",
                          skills=skills, preloaded=[{"name": "k8s-pod-triage", "body": body}])
    sysmsg = msgs[0]["content"]
    assert "可用技能" in sysmsg and "k8s-pod-triage" in sysmsg
    assert "本次参考的技能全文" in sysmsg and "Pod 排障" in sysmsg

    seen = []
    ts = build_toolset("http://127.0.0.1:4121", admin_token, skills=skills,
                       on_skill=seen.append)
    assert "load_skill" in ts.names
    res = ts.dispatch("load_skill", {"name": "k8s-pod-triage"})
    assert res["name"] == "k8s-pod-triage" and "步骤" in res["body"]
    assert seen == ["k8s-pod-triage"]

    bad = ts.dispatch("load_skill", {"name": "不存在"})
    assert bad["error"] == "unknown_skill"
