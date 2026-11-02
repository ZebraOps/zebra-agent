"""跨会话记忆：记什么、怎么注入、怎么找回历史。"""
import pytest

from assistant import memory
from assistant.context import build_messages
from assistant.tools import build_toolset

USER = "mem-test-user"


@pytest.fixture(autouse=True)
def clean():
    memory.clear(USER)
    yield
    memory.clear(USER)


def test_add_list_delete():
    mid = memory.add(USER, "用户偏好先给结论再给依据", kind="preference", source="page")
    items = memory.list_for(USER)
    assert items[0]["content"].startswith("用户偏好") and items[0]["kind"] == "preference"
    memory.delete(USER, mid)
    assert memory.list_for(USER) == []


def test_duplicate_is_upsert_not_error():
    memory.add(USER, "集群 id=1 是 kind 本地集群")
    memory.add(USER, "集群 id=1 是 kind 本地集群")
    assert len(memory.list_for(USER)) == 1


def test_prompt_block_injected_into_system():
    memory.add(USER, "应用 todo-service 的 id 是 1")
    text, ids = memory.prompt_block(USER)
    assert "关于当前用户的记忆" in text and "todo-service" in text and ids

    msgs = build_messages("", {"path": "/agent"}, [], "看下应用",
                          skills=[], preloaded=None)
    msgs[0]["content"] += chr(10) + text
    assert "todo-service" in msgs[0]["content"]


def test_remember_and_recall_tools(admin_token):
    ts = build_toolset("http://127.0.0.1:4121", admin_token, skills=[], memory_user=USER)
    assert "remember" in ts.names and "recall_history" in ts.names

    res = ts.dispatch("remember", {"content": "这个用户叫大明，SRE", "kind": "fact"})
    assert res["ok"] and res["id"]
    assert any("大明" in m["content"] for m in memory.list_for(USER))

    bad = ts.dispatch("remember", {"content": ""})
    assert bad["error"] == "bad_memory"


def test_recall_history_searches_own_messages_only(admin_token):
    from assistant import sessions
    sid = sessions.create(USER, title="探针调整")
    sessions.append(sid, "user", "把 todo-service 的探针地址改成 /readyz")
    sid2 = sessions.create("other-user", title="别人")
    sessions.append(sid2, "user", "todo-service 的探针地址也要改")

    ts = build_toolset("http://127.0.0.1:4121", admin_token, skills=[], memory_user=USER)
    out = ts.dispatch("recall_history", {"keyword": "todo-service"})
    assert out["count"] >= 1
    ids = {i["session_id"] for i in out["items"]}
    assert sid in ids
    # 关键断言：绝不能捞到别人的会话
    assert sid2 not in ids, out["items"]

    assert ts.dispatch("recall_history", {"keyword": "x"})["count"] == 0

    from assistant.model_cli import _conn
    with _conn() as c, c.cursor() as cur:            # 清掉测试会话，别污染真实数据
        cur.execute("DELETE FROM agent_session WHERE id = ANY(%s)", ([sid, sid2],))


def test_memory_api(admin_token):
    from fastapi.testclient import TestClient
    import assistant.api as api_mod
    c = TestClient(api_mod.app)
    h = {"Authorization": f"Bearer {admin_token}"}
    r = c.post("/assistant/memory", headers=h, json={"content": "接口写入的记忆", "kind": "fact"})
    assert r.status_code == 200
    items = c.get("/assistant/memory", headers=h).json()["items"]
    assert any("接口写入" in i["content"] for i in items)
    mid = items[0]["id"]
    assert c.delete(f"/assistant/memory/{mid}", headers=h).status_code == 200
