"""外部 MCP 服务器接入运行时：会话池 + 工具映射。"""
import json
import os
import sys

import pytest

from assistant import mcp_admin, mcp_runtime
from assistant.tools import build_toolset


@pytest.fixture(scope="module")
def demo_server():
    sid = mcp_admin.add_server(name="demo-mcp-test", transport="stdio", command=sys.executable,
                              args=[str(__import__("pathlib").Path(__file__).resolve().parents[1]
                                        / "tools" / "demo_mcp_server.py")],
                              desc="测试用最小 MCP 服务器")
    yield sid
    mcp_admin.delete_server(sid)


def test_tool_name_is_openai_safe():
    assert mcp_runtime.tool_name("demo-mcp", "echo") == "mcp_demo-mcp__echo"
    assert mcp_runtime.tool_name("a b/c", "x.y") == "mcp_a_b_c__x_y"


def test_session_lists_and_calls(demo_server):
    srv = [s for s in mcp_admin.list_servers() if s["id"] == demo_server][0]
    sess = mcp_runtime.session_for(srv)
    tools = sess.list_tools()
    names = [t["name"] for t in tools]
    assert "echo" in names and "now" in names

    res = sess.call("echo", {"text": "hi"})
    assert res["is_error"] is False and "hi" in res["content"]

    # 第二次走缓存，不该再连一次
    assert sess.list_tools(force=False)[0]["name"]


def test_external_tools_into_toolset(demo_server, admin_token):
    servers = mcp_admin.enabled_servers(allow_write=False)
    ts = build_toolset("http://127.0.0.1:4121", admin_token, allow_write=False,
                       skills=[], external_servers=servers)
    ext = [n for n in ts.names if n.startswith("mcp_demo-mcp-test__")]
    assert ext, ts.names
    out = ts.dispatch(ext[0], {"text": "外部工具"})
    assert "外部工具" in out["content"]
    # schema 透传
    sch = [s for s in ts.schemas if s["function"]["name"] == ext[0]][0]
    assert sch["function"]["parameters"]["type"] == "object"


def test_control_plane_write_tools_not_exposed_externally(admin_token):
    """incident_open/advance 必须走受控路径，不能被外部副本绕过 allow_write。"""
    servers = mcp_admin.enabled_servers(allow_write=False)
    ts = build_toolset("http://127.0.0.1:4121", admin_token, allow_write=False,
                       skills=[], external_servers=servers)
    assert "incident_open" not in ts.names           # allow_write=False 本就不给
    assert not any(n.endswith("__incident_open") for n in ts.names)
    assert not any(n.endswith("__incident_advance") for n in ts.names)
