"""验证规则：equals / equals_from_body（简写与映射两种写法）。"""
from mcp_server.zebra_mcp.registry import run_verify


class _Client:
    def __init__(self, body):
        self._body = body

    def call(self, method, path, params=None, query=None, body=None):
        return {"http_status": 200, "body": self._body}


REG = {"t": {"get": {"id": "get", "method": "GET", "path": "/x/{id}", "params": ["id"]}}}


def test_equals_from_body_shorthand():
    rule = {"then": {"tool": "t", "action": "get", "params_from": "path"},
            "expect": {"http_status": 200, "json_path": "data.url", "equals_from_body": "url"}}
    ok = run_verify(rule, REG, _Client({"data": {"url": "/healthz"}}), {"id": 1},
                    request_body={"url": "/healthz"})
    assert ok["status"] == "verified", ok

    bad = run_verify(rule, REG, _Client({"data": {"url": "/readyz"}}), {"id": 1},
                     request_body={"url": "/healthz"})
    assert bad["status"] == "failed"


def test_equals_from_body_mapping_and_plain_equals():
    rule = {"then": {"tool": "t", "action": "get", "params_from": "path"},
            "expect": {"json_path": "data.url", "equals_from_body": {"data.url": "url"}}}
    assert run_verify(rule, REG, _Client({"data": {"url": "/a"}}), {}, request_body={"url": "/a"})["status"] == "verified"

    rule2 = {"then": {"tool": "t", "action": "get", "params_from": "path"},
             "expect": {"json_path": "data.url", "equals": "/b"}}
    assert run_verify(rule2, REG, _Client({"data": {"url": "/b"}}), {})["status"] == "verified"
    assert run_verify(rule2, REG, _Client({"data": {"url": "/c"}}), {})["status"] == "failed"
