"""写操作两阶段记账：先 in-flight，再补结果；记账不可用就拒绝写。

这些测试不碰真网关，用一个假 client 明确控制「执行成功/失败/抛异常」。
"""
from pathlib import Path

import pytest

from mcp_server.zebra_mcp.registry import make_tool_impl
from mcp_server.zebra_mcp.store import Store

TOOL = {
    "name": "demo_app", "service": "demo", "resource": "app", "risk_max": "write",
    "description": "测试用",
    "actions": [
        {"action": "get", "method": "GET", "path": "/app/{id}", "gw_path": "/app/{id}",
         "perm": "demo:get", "risk": "read", "params": ["id"], "id": "get_one"},
        {"action": "update", "method": "PUT", "path": "/app/{id}", "gw_path": "/app/{id}",
         "perm": "demo:update", "risk": "write", "params": ["id"], "id": "update_one"},
    ],
}
REG = {"demo_app": {a["id"]: a for a in TOOL["actions"]}}
RULES = {("demo_app", "update_one"): {
    "then": {"tool": "demo_app", "action": "get_one", "params_from": "path"},
    "expect": {"http_status": 200, "json_path": "data.url", "equals_from_body": "url"}}}


class FakeClient:
    def __init__(self, write_status=200, get_url="/new", raise_on_write=False):
        self.write_status, self.get_url, self.raise_on_write = write_status, get_url, raise_on_write

    def call(self, method, path, params=None, query=None, body=None):
        if method == "PUT":
            if self.raise_on_write:
                raise ConnectionError("gateway down")
            return {"http_status": self.write_status, "body": {"code": self.write_status}}
        return {"http_status": 200, "body": {"data": {"url": self.get_url}}}


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "calls.jsonl", actor="tester", trace_id="t-atomic")
    if not s.available:
        pytest.skip("PG 不可用，跳过记账测试")
    return s


def _impl(client, store, allow_write=True):
    return make_tool_impl(TOOL, client, store=store, registry=REG, rules=RULES, hints={},
                          allow_write=allow_write)


def test_write_records_before_and_after(store):
    impl = _impl(FakeClient(), store)
    res = impl(action="update_one", params={"id": 1}, body={"url": "/new"},
               approval_id=_approved(store))
    assert res["http_status"] == 200
    with store._conn.cursor() as cur:
        cur.execute("""SELECT exec_state, verify_status, finished_at IS NOT NULL
                       FROM agent_tool_call WHERE trace_id='t-atomic'
                         AND COALESCE(args->>'action','')='update_one' ORDER BY id DESC LIMIT 1""")
        row = cur.fetchone()
    assert row[0] == "done" and row[1] == "verified" and row[2] is True


def test_upstream_exception_leaves_unknown_not_silent(store):
    impl = _impl(FakeClient(raise_on_write=True), store)
    res = impl(action="update_one", params={"id": 1}, body={"url": "/new"},
               approval_id=_approved(store))
    assert res["error"] == "upstream_failed"
    with store._conn.cursor() as cur:
        cur.execute("""SELECT exec_state FROM agent_tool_call
                       WHERE trace_id='t-atomic'
                         AND COALESCE(args->>'action','')='update_one'
                       ORDER BY id DESC LIMIT 1""")
        assert cur.fetchone()[0] == "unknown"


def test_verify_crash_keeps_write_record(store, monkeypatch):
    import mcp_server.zebra_mcp.registry as reg
    monkeypatch.setattr(reg, "run_verify", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    impl = _impl(FakeClient(), store)
    res = impl(action="update_one", params={"id": 1}, body={"url": "/new"},
               approval_id=_approved(store))
    assert res["_verify"]["status"] == "verify_error"
    with store._conn.cursor() as cur:
        cur.execute("""SELECT exec_state, verify_status FROM agent_tool_call
                       WHERE trace_id='t-atomic'
                         AND COALESCE(args->>'action','')='update_one'
                       ORDER BY id DESC LIMIT 1""")
        row = cur.fetchone()
    assert row == ("done", "verify_error")


def test_audit_unavailable_refuses_write(tmp_path):
    class DeadStore:
        available = False

        def get_approval(self, approval_id):          # 审批校验先过，才会走到记账
            from mcp_server.zebra_mcp.store import args_digest
            args = {"action": "update_one", "params": {"id": 1}, "query": {}, "body": {"url": "/new"}}
            return {"id": approval_id, "tool": "demo_app", "action": "update_one",
                    "status": "approved", "decided_by": "测试",
                    "args_digest": args_digest(args), "args": args}

        def begin_call(self, **kwargs):
            raise RuntimeError("PG 不可用")

        def log_call(self, **kwargs):
            pass

    impl = _impl(FakeClient(), DeadStore())
    res = impl(action="update_one", params={"id": 1}, body={"url": "/new"}, approval_id=1)
    assert res["error"] == "audit_unavailable"


def _approved(store) -> int:
    """造一张已批准的审批单。"""
    aid = store.create_approval(tool="demo_app", action="update_one", perm="demo:update",
                                risk="write",
                                args={"action": "update_one", "params": {"id": 1},
                                      "query": {}, "body": {"url": "/new"}}, origin="agent")
    store.decide(aid, approve=True, by="测试")
    return aid
