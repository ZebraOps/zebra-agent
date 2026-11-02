from mcp_server.zebra_mcp import registry


def test_catalog_has_24_tools():
    c = registry.load_catalog()
    assert len(c["tools"]) == 24
    assert sum(len(t["actions"]) for t in c["tools"]) >= 150


def test_verify_rules_loaded():
    rules = registry.load_verify_rules()
    assert isinstance(rules, dict)
    assert all(isinstance(k, tuple) and len(k) == 2 for k in rules)


def test_make_tool_impl_exposes_read_actions():
    c = registry.load_catalog()
    tool = next(t for t in c["tools"] if t["name"] == "rbac_users")
    impl = registry.make_tool_impl(tool, client=None, store=None, registry={}, rules={}, hints={})
    assert impl is not None
    assert "list" in impl._action_help
