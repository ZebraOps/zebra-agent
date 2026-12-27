"""第二期核心功能与业务服务拓扑回归测试。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from agent_api.topology import snapshot
from mcp_server.zebra_mcp.incidents import TRANSITIONS

ROOT = Path(__file__).resolve().parents[1]


def test_topology_includes_business_and_local_views():
    snap = snapshot(force=True, token=None)
    assert "business" in snap["views"], "缺少业务服务拓扑视图"
    assert "local" in snap["views"], "缺少本地全栈拓扑视图"
    node_ids = {n["id"] for n in snap["nodes"]}
    for must_have in ("gw", "rbac", "cicd", "rag", "alert", "job", "pg", "vm", "vmalert", "grafana"):
        assert must_have in node_ids, f"拓扑节点缺少本地核心组件 {must_have}"
    pg_node = next(n for n in snap["nodes"] if n["id"] == "pg")
    assert "15432" in pg_node["bind"] or pg_node["state"] in ("ok", "down")


def test_incident_awaiting_approval_allows_rejection_fallback_to_plan():
    assert "plan" in TRANSITIONS["awaiting_approval"], "审批被驳回时 awaiting_approval 必须支持退回 plan"


def test_agent_eval_30_benchmark_cases_pass():
    import sys
    spec = importlib.util.spec_from_file_location("agent_eval", ROOT / "deploy" / "scripts" / "agent-eval.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    assert len(mod.CASES) == 30
    report = mod.run_benchmark(mode="stub")
    s = report["summary"]
    assert s["total_cases"] == 30
    assert s["passed_cases"] == 30, [c for c in report["cases"] if not c["passed"]]
    assert s["hallucinated_tool_rate"] == 0.0
