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


def test_memory_prune_keeps_useful_ones():
    """超过上限时，按 hits / 手动添加 / 新旧 淘汰，而不是一股脑删最新的。"""
    for i in range(3):
        memory.add(USER, f"临时事实 {i}", kind="fact")
    # 制造一条「常被用到」的记忆
    hot = memory.add(USER, "常用：应用 todo-service id=1", kind="fact")
    with memory._conn() as c, c.cursor() as cur:
        cur.execute("UPDATE agent_memory SET hits = 20 WHERE id = %s", (hot,))
    manual = memory.add(USER, "手动写的重要约定", kind="decision", source="page")

    deleted = memory.prune(USER, keep=2)
    assert deleted >= 1
    left = {m["content"] for m in memory.list_for(USER)}
    assert "常用：应用 todo-service id=1" in left
    assert "手动写的重要约定" in left
    assert not any("临时事实" in c for c in left)


def test_prune_api(admin_token):
    from fastapi.testclient import TestClient
    import assistant.api as api_mod
    c = TestClient(api_mod.app)
    h = {"Authorization": f"Bearer {admin_token}"}
    assert c.post("/assistant/memory/prune", headers=h).status_code == 200


def test_title_summary_fallback_and_clean():
    """起标题：模型不可用时退回首条消息，绝不抛。"""
    from assistant import titles

    class Boom:
        def chat(self, **kwargs):
            raise RuntimeError("no model")

    assert titles.summarize(Boom(), "看看这个 pod", "答案") == ""
    assert titles._clean("「查询 kube-system 的 Pod。」") == "查询 kube-system 的 Pod"


def test_title_rejects_answer_echo():
    """模型把答案当标题交回来时必须拒绝，退回首条消息。"""
    from assistant import titles

    class Echo:
        def chat(self, **kwargs):
            class R:
                content = "集群里有 8 个 pod"
            return R()

    assert titles.summarize(Echo(), "集群有几个 pod", "集群里有 8 个 pod，分别是 coredns…") == ""


def test_soft_delete_and_restore():
    mid = memory.add(USER, "会被归档的一条", kind="fact")
    memory.delete(USER, mid)
    assert all(m["id"] != mid for m in memory.list_for(USER))          # 不在注入列表
    archived = memory.list_archived(USER)
    assert any(m["id"] == mid for m in archived)                        # 但仍可查

    memory.restore(USER, mid)
    assert any(m["id"] == mid for m in memory.list_for(USER))
    assert all(m["id"] != mid for m in memory.list_archived(USER))


def test_prune_is_soft():
    for i in range(3):
        memory.add(USER, f"临时 {i}")
    hot = memory.add(USER, "常用记忆")
    with memory._conn() as c, c.cursor() as cur:
        cur.execute("UPDATE agent_memory SET hits = 9 WHERE id = %s", (hot,))
    memory.prune(USER, keep=1)
    alive = {m["content"] for m in memory.list_for(USER)}
    assert alive == {"常用记忆"}
    assert memory.list_archived(USER), "被淘汰的应该是归档而不是消失"


def test_readd_revives_archived():
    mid = memory.add(USER, "同一条内容")
    memory.delete(USER, mid)
    mid2 = memory.add(USER, "同一条内容")
    assert mid2 == mid                                                  # 复用同一行
    assert any(m["id"] == mid for m in memory.list_for(USER))            # 自动复活
