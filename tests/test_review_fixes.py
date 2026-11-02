"""独立评审（deleg_7fb28e44）发现的问题，逐条用测试钉住。"""
import json
import types
import urllib.request

from fastapi.testclient import TestClient

import assistant.api as api_mod
from assistant.context import build_messages
from assistant.loop import run_turn
from assistant.tools import build_toolset
from mcp_server.zebra_mcp.registry import _origin_of

GATEWAY = "http://127.0.0.1:4121"


def _agent_token() -> str:
    import re
    env = open("deploy/.env", encoding="utf-8").read()
    pw = re.search(r"^ZEBRA_AGENT_PASSWORD=(.+)$", env, re.M).group(1).strip()
    req = urllib.request.Request(
        f"{GATEWAY}/rbac/login/access-token",
        data=json.dumps({"username": "agent-mcp", "password": pw}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)["data"]["token"]


# ---------- C1：会话 IDOR ----------
def test_other_users_session_is_404(monkeypatch, admin_token):
    monkeypatch.setattr(api_mod, "build_model", lambda: _FakeGW())
    monkeypatch.setattr(api_mod, "build_toolset_for", lambda *a, **kw: _FakeTS())
    client = TestClient(api_mod.app)

    r = client.post("/assistant/chat", json={"message": "建个会话"},
                    headers={"Authorization": f"Bearer {admin_token}"})
    sid = json.loads(r.text.split("data:")[1].splitlines()[0])["session_id"]

    # 换一个用户（agent-mcp）去读 admin 的会话
    other = client.get(f"/assistant/sessions/{sid}/messages",
                       headers={"Authorization": f"Bearer {_agent_token()}"})
    assert other.status_code == 404

    # 也不许拿别人的 session_id 继续提问
    hijack = client.post("/assistant/chat", json={"message": "偷看", "session_id": sid},
                         headers={"Authorization": f"Bearer {_agent_token()}"})
    assert "会话不存在" in hijack.text


# ---------- C2：llm_call 与 tool_call 共用一个 trace_id ----------
def test_tool_call_uses_given_trace_id(admin_token):
    trace = "xm-review-trace-1"
    ts = build_toolset(GATEWAY, admin_token, trace_id=trace, actor="xiaoma:admin")
    assert ts.dispatch("rbac_users", {"action": "list", "query": {"page": 1, "page_size": 1}})

    from assistant.model_cli import _conn
    with _conn() as c, c.cursor() as cur:
        cur.execute("SELECT count(*) FROM agent_tool_call WHERE trace_id = %s", (trace,))
        assert cur.fetchone()[0] >= 1
        cur.execute("SELECT count(*) FROM agent_trace WHERE trace_id = %s", (trace,))
        assert cur.fetchone()[0] == 1


# ---------- C3：只读模式不暴露控制面写工具 ----------
def test_control_tools_respect_readonly(admin_token):
    ts = build_toolset(GATEWAY, admin_token, allow_write=False)
    names = {sc["function"]["name"] for sc in ts.schemas}
    assert "incident_list" in names and "approval_list" in names
    assert "incident_advance" not in names and "incident_open" not in names


# ---------- C4：机器身份开单必须标 agent ----------
def test_origin_is_derived_from_actor():
    assert _origin_of("xiaoma:admin") == "agent"
    assert _origin_of("agent-mcp") == "agent"
    assert _origin_of("陈文明") == "human"
    assert _origin_of(None) == "human"


# ---------- I5：单步 tool_call 数量上限 ----------
def test_calls_per_step_are_capped():
    class GW:
        def __init__(self):
            self.n = 0

        def chat(self, messages, tools=None, temperature=0.2):
            self.n += 1
            calls = [{"id": f"c{i}", "name": "t", "args": {"i": i}} for i in range(20)]
            return types.SimpleNamespace(content="", tool_calls=calls, prompt_tokens=1,
                                         completion_tokens=1, cost=0.0, latency_ms=1)

    class TS:
        schemas = [{"type": "function", "function": {"name": "t", "parameters": {}}}]
        names = ["t"]

        def __init__(self):
            self.calls = 0

        def dispatch(self, name, args):
            self.calls += 1
            return {"http_status": 200}

    ts = TS()
    run_turn(GW(), ts, [{"role": "user", "content": "x"}], max_steps=1)
    assert ts.calls == 8        # MAX_CALLS_PER_STEP


# ---------- I6：字符预算 ----------
def test_history_char_budget():
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": "x" * 5000} for i in range(10)]
    msgs = build_messages("sys", None, history, "现在呢", max_turns=8, max_chars=12000)
    body_chars = sum(len(m["content"]) for m in msgs[1:-1])
    assert body_chars <= 12000
    assert msgs[-1]["content"] == "现在呢"


# ---------- I1：当前问题不能进 prompt 两次 ----------
def test_current_question_appears_once():
    history = [{"role": "user", "content": "早先的问题"}]
    msgs = build_messages("sys", None, history, "现在的问题")
    joined = [m["content"] for m in msgs]
    assert sum(1 for c in joined if c == "现在的问题") == 1


class _FakeGW:
    def __init__(self, *a, **kw):
        self.recorder = None

    def chat(self, messages, tools=None, temperature=0.2):
        if self.recorder:
            self.recorder({"model": "fake", "prompt_tokens": 1, "completion_tokens": 1,
                           "cost": 0.0, "latency_ms": 1, "status": "ok", "error": None})
        return types.SimpleNamespace(content="好", tool_calls=[], prompt_tokens=1,
                                     completion_tokens=1, cost=0.0, latency_ms=1)


class _FakeTS:
    schemas = []
    names = []

    def dispatch(self, name, args):
        return {"http_status": 200}
