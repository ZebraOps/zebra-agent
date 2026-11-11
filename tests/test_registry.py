from mcp_server.zebra_mcp import registry


def test_catalog_shape():
    """目录结构自检（不再钉死具体工具数：接口在长，工具数会跟着变）。"""
    c = registry.load_catalog()
    names = [t["name"] for t in c["tools"]]
    assert len(names) == len(set(names)), "工具名重复"
    assert len(names) >= 24
    assert sum(len(t["actions"]) for t in c["tools"]) >= 150
    assert all(t["actions"] for t in c["tools"]), "存在没有动作的空工具"
    # k8s 必须按资源拆开：一个 tool 装 30+ 动作时模型选择不可靠
    assert "cicd_k8s" not in names
    assert {"cicd_k8s_pods", "cicd_k8s_configmaps", "cicd_k8s_workloads"} <= set(names)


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
