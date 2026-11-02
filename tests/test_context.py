from assistant.context import build_messages


def test_trims_history_and_injects_page_ctx():
    history = [{"role": "user", "content": f"q{i}"} if i % 2 == 0 else
               {"role": "assistant", "content": f"a{i}"} for i in range(20)]
    msgs = build_messages("sys", {"path": "/agent/console", "incident_id": 12}, history, "现在呢")
    assert msgs[0]["role"] == "system"
    assert "/agent/console" in msgs[0]["content"]
    assert "12" in msgs[0]["content"]
    assert len(msgs) == 1 + 16 + 1
    assert msgs[-1] == {"role": "user", "content": "现在呢"}


def test_drops_tool_messages_and_leading_assistant():
    history = [
        {"role": "assistant", "content": "我先看看"},
        {"role": "tool", "content": "{\"raw\": \"...\"}"},
        {"role": "user", "content": "好"},
        {"role": "assistant", "content": "查到了"},
    ]
    msgs = build_messages("sys {path} {selection}", {"path": "/x", "cluster_id": 1}, history, "继续")
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    assert "cluster_id" in msgs[0]["content"]


def test_empty_history():
    msgs = build_messages("sys {path} {selection}", None, [], "你好")
    assert len(msgs) == 2 and msgs[-1]["content"] == "你好"
