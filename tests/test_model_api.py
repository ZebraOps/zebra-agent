"""模型配置页的后端契约：key 只写不读、写操作要权限点、测试连接真调一次。"""
import json

from fastapi.testclient import TestClient

import assistant.api as api_mod


def _client() -> TestClient:
    return TestClient(api_mod.app)


def test_list_requires_auth():
    assert _client().get("/assistant/models").status_code == 401


def test_create_never_echoes_key(admin_token):
    c = _client()
    r = c.post("/assistant/models", headers={"Authorization": f"Bearer {admin_token}"},
               json={"provider": "deepseek", "model": "api-key-echo-test",
                     "base_url": "https://api.deepseek.com/v1",
                     "api_key": "sk-super-secret-9999", "cost_in": 0.001, "cost_out": 0.002})
    assert r.status_code == 200
    mid = r.json()["id"]

    listing = c.get("/assistant/models", headers={"Authorization": f"Bearer {admin_token}"}).json()["items"]
    row = next(x for x in listing if x["id"] == mid)
    assert "sk-super-secret-9999" not in json.dumps(listing)
    assert row["key_masked"].startswith("sk-***")
    assert row["key_masked"].endswith("9999")

    c.delete(f"/assistant/models/{mid}", headers={"Authorization": f"Bearer {admin_token}"})


def test_patch_updates_and_masks(admin_token):
    c = _client()
    mid = c.post("/assistant/models", headers={"Authorization": f"Bearer {admin_token}"},
                 json={"provider": "p", "model": "patch-test", "base_url": "https://x/v1",
                       "api_key": "old-key-1111"}).json()["id"]
    r = c.patch(f"/assistant/models/{mid}", headers={"Authorization": f"Bearer {admin_token}"},
                json={"api_key": "new-key-2222", "max_tokens": 512})
    assert r.status_code == 200
    row = next(x for x in c.get("/assistant/models", headers={"Authorization": f"Bearer {admin_token}"}).json()["items"]
               if x["id"] == mid)
    assert row["key_masked"].endswith("2222") and row["max_tokens"] == 512
    c.delete(f"/assistant/models/{mid}", headers={"Authorization": f"Bearer {admin_token}"})


def test_test_endpoint_reports_failure_without_leaking_key(admin_token):
    c = _client()
    mid = c.post("/assistant/models", headers={"Authorization": f"Bearer {admin_token}"},
                 json={"provider": "p", "model": "bad-endpoint-test",
                       "base_url": "http://127.0.0.1:9/v1", "api_key": "sk-leak-me-7777"}).json()["id"]
    r = c.post(f"/assistant/models/{mid}/test", headers={"Authorization": f"Bearer {admin_token}"})
    body = r.json()
    assert body["ok"] is False
    assert "sk-leak-me-7777" not in json.dumps(body)
    c.delete(f"/assistant/models/{mid}", headers={"Authorization": f"Bearer {admin_token}"})


def test_write_requires_model_perm():
    """agent-mcp 没有 agent:model:write，必须 403。"""
    import re
    import urllib.request
    env = open("deploy/.env", encoding="utf-8").read()
    pw = re.search(r"^ZEBRA_AGENT_PASSWORD=(.+)$", env, re.M).group(1).strip()
    req = urllib.request.Request("http://127.0.0.1:4121/rbac/login/access-token",
                                 data=json.dumps({"username": "agent-mcp", "password": pw}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        token = json.load(r)["data"]["token"]
    resp = _client().post("/assistant/models", headers={"Authorization": f"Bearer {token}"},
                          json={"provider": "p", "model": "x", "base_url": "https://x/v1"})
    assert resp.status_code == 403
