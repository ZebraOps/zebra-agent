"""对账逻辑的单元测试。

这里测的是「判断」，不是「接口」：四种情况必须分别落到 done / unknown，
而且**不能自动重放**写操作——对账只把未知缩小成已知。
"""
import json
from unittest.mock import MagicMock

import pytest

from mcp_server.zebra_mcp.reconcile import reconcile_once, _split_args


def make_store(rows):
    store = MagicMock()
    store.pending_writes.return_value = rows
    return store


def row(call_id=1, tool="rbac_roles", action="update_one", args=None):
    return {"id": call_id, "tool": tool, "action": action,
            "args": json.dumps(args or {"params": {"role_id": 2}, "query": {}, "body": {"role_name": "x"}})}


REGISTRY = {"rbac_roles": {"update_one": {"method": "GET", "path": "/probe/{role_id}"}}}
RULES = {("rbac_roles", "update_one"): {"then": {"tool": "rbac_roles", "action": "update_one"},
                                        "expect": {"http_status": 200}}}


def test_verified_becomes_done():
    store = make_store([row()])
    out = reconcile_once(store=store, registry=REGISTRY, rules=RULES,
                         verify_fn=lambda *a, **k: {"status": "verified"})
    assert out[0]["exec_state"] == "done"
    store.resolve_write.assert_called_once()
    kwargs = store.resolve_write.call_args.kwargs
    assert kwargs["exec_state"] == "done"


def test_not_verified_becomes_unknown_not_replay():
    store = make_store([row()])
    out = reconcile_once(store=store, registry=REGISTRY, rules=RULES,
                         verify_fn=lambda *a, **k: {"status": "failed", "detail": "字段不符"})
    assert out[0]["exec_state"] == "unknown"
    # 关键：只改账，不重放任何写
    assert store.resolve_write.call_args.kwargs["exec_state"] == "unknown"
    assert "可能未生效" in store.resolve_write.call_args.kwargs["note"]


def test_no_rule_marks_unknown_with_reason():
    store = make_store([row(tool="cicd_templates", action="update_one")])
    out = reconcile_once(store=store, registry=REGISTRY, rules=RULES,
                         verify_fn=lambda *a, **k: {"status": "verified"})
    assert out[0]["exec_state"] == "unknown"
    assert "没有验证规则" in out[0]["note"]


def test_verify_exception_does_not_crash():
    store = make_store([row()])

    def boom(*a, **k):
        raise RuntimeError("网关 502")

    out = reconcile_once(store=store, registry=REGISTRY, rules=RULES, verify_fn=boom)
    assert out[0]["exec_state"] == "unknown"
    assert "RuntimeError" in out[0]["note"]


def test_dry_run_does_not_write():
    store = make_store([row()])
    reconcile_once(store=store, registry=REGISTRY, rules=RULES,
                   verify_fn=lambda *a, **k: {"status": "verified"}, dry_run=True)
    store.resolve_write.assert_not_called()


def test_args_shapes_are_tolerated():
    assert _split_args("not json") == ({}, {}, None)
    assert _split_args(None) == ({}, {}, None)
    # body 缺席时保留 None：这与真实写路径一致（GET 类写不带 body）
    assert _split_args({"params": {"a": 1}}) == ({"a": 1}, {}, None)
    assert _split_args({"query": {"ns": "default"}}) == ({}, {"ns": "default"}, None)
    assert _split_args(json.dumps({"body": {"b": 2}})) == ({}, {}, {"b": 2})


def test_empty_pending_is_noop():
    store = make_store([])
    assert reconcile_once(store=store, registry=REGISTRY, rules=RULES,
                          verify_fn=lambda *a, **k: {}) == []
    store.resolve_write.assert_not_called()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
