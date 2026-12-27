"""工具面收窄的边界：哪几页必须给全量工具，哪几页按域收窄。

背景（产品决定）：首页 /home 和智能体 /agent/* 是「什么都可能问」的入口，
不能因为按页面收窄而让模型少工具；业务页（/org /permission /publish /gateway）
才收窄。这条边界是刻意的，写死成测试，防止以后改路由或改映射时被动摇。
"""
import json

from assistant.tools import DOMAIN_PREFIXES, domain_for_path

# 不需要 build_toolset（那要起网关）；这里只锁「路径→域」的判定，
# 域为 None 时 set_focus(None) 就是全量，等价于原来不带 page_ctx 的行为。
FULL_TOOL_PAGES = ["/home", "/", "/agent/approvals", "/agent/mcp", "/agent/console",
                   "/agent/models", "/agent/memory", "/agent/topology"]


def test_full_tool_pages_are_not_narrowed():
    for path in FULL_TOOL_PAGES:
        assert domain_for_path(path) is None, f"{path} 不该被收窄"
    # 没有页面信息（比如后端脚本、定时任务）也必须给全量
    assert domain_for_path(None) is None
    assert domain_for_path("") is None


def test_business_pages_map_to_expected_domain():
    cases = {
        "/org/dept": "rbac", "/org/users": "rbac", "/org/jobs": "rbac",
        "/org/positions": "rbac",
        "/permission/roles": "rbac", "/permission/menus": "rbac",
        "/permission/groups": "rbac", "/permission/functions": "rbac",
        "/permission/component": "rbac", "/permission/author": "rbac",
        "/publish/applications": "cicd", "/publish/repos": "cicd",
        "/publish/tasks": "cicd", "/publish/templates/build": "cicd",
        "/publish/config/env": "cicd", "/publish/container/k8s": "cicd",
        "/publish/container/linux": "cicd",
        "/gateway/routes": "gateway", "/gateway/whitelist": "gateway",
        "/governance/logs": "gateway",
        "/alerts": "alert", "/playbooks": "alert",
        "/mappings": "alert", "/notification": "alert",
        "/jobs": "job",
    }
    for path, want in cases.items():
        assert domain_for_path(path) == want, f"{path} 应归到 {want}"
    # 映射出来的域必须是真实存在的域，不然 set_focus 会当成「不认识」退化成全量
    assert set(cases.values()) <= DOMAIN_PREFIXES


def test_unknown_page_falls_back_to_full():
    for path in ["/whatever", "/404", "/login"]:
        assert domain_for_path(path) is None
