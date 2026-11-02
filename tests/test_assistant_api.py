import types

from fastapi.testclient import TestClient

import assistant.api as api_mod


class FakeGW:
    def __init__(self, *a, **kw):
        self.recorder = None

    def chat(self, messages, tools=None, temperature=0.2):
        if self.recorder:      # 与真 ModelGateway 一致：每次调用都会记账
            self.recorder({"model": "fake", "prompt_tokens": 10, "completion_tokens": 5,
                           "cost": 0.0, "latency_ms": 3, "status": "ok", "error": None})
        return types.SimpleNamespace(content="集群里有 8 个 pod", tool_calls=[],
                                     prompt_tokens=10, completion_tokens=5, cost=0.0, latency_ms=3)


class FakeTS:
    schemas = []
    names = ["t"]

    def dispatch(self, name, args):
        return {"http_status": 200, "body": {"ok": True}}


def test_chat_requires_jwt():
    client = TestClient(api_mod.app)
    r = client.post("/assistant/chat", json={"message": "x"})
    assert r.status_code == 401


def test_chat_streams_events(monkeypatch, admin_token):
    monkeypatch.setattr(api_mod, "build_model", lambda: FakeGW())
    monkeypatch.setattr(api_mod, "build_toolset_for", lambda principal, token: FakeTS())
    client = TestClient(api_mod.app)
    r = client.post("/assistant/chat",
                    json={"message": "集群有几个 pod", "page_ctx": {"path": "/agent/console"}},
                    headers={"Authorization": f"Bearer {admin_token}"})
    assert r.status_code == 200
    body = r.text
    assert "event: session" in body
    assert "event: answer" in body
    assert "event: done" in body
    assert "8 个 pod" in body


def test_session_is_persisted(monkeypatch, admin_token):
    monkeypatch.setattr(api_mod, "build_model", lambda: FakeGW())
    monkeypatch.setattr(api_mod, "build_toolset_for", lambda principal, token: FakeTS())
    client = TestClient(api_mod.app)
    r = client.post("/assistant/chat", json={"message": "记一下这个会话"},
                    headers={"Authorization": f"Bearer {admin_token}"})
    sid = [line for line in r.text.splitlines() if line.startswith("data:")][0]
    import json as _json
    session_id = _json.loads(sid[5:])["session_id"]
    msgs = client.get(f"/assistant/sessions/{session_id}/messages",
                      headers={"Authorization": f"Bearer {admin_token}"}).json()["items"]
    roles = [m["role"] for m in msgs]
    assert "user" in roles and "assistant" in roles
    assert any("8 个 pod" in (m["content"] or "") for m in msgs)


def test_llm_call_is_recorded(monkeypatch, admin_token):
    monkeypatch.setattr(api_mod, "build_model", lambda: FakeGW())
    monkeypatch.setattr(api_mod, "build_toolset_for", lambda principal, token: FakeTS())
    client = TestClient(api_mod.app)
    client.post("/assistant/chat", json={"message": "记一下用量"},
                headers={"Authorization": f"Bearer {admin_token}"})
    from assistant.model_cli import _conn
    with _conn() as c, c.cursor() as cur:
        cur.execute("SELECT count(*) FROM agent_llm_call WHERE trace_id LIKE 'xm-%'")
        assert cur.fetchone()[0] >= 1
