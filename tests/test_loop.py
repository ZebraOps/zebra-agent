import json
import types

from assistant.loop import run_turn


def gw_scripted(responses):
    """每次 chat 依次返回 responses 里的项；记录调用次数。"""
    class GW:
        def __init__(self):
            self.n = 0

        def chat(self, messages, tools=None, temperature=0.2):
            r = responses[min(self.n, len(responses) - 1)]
            self.n += 1
            return types.SimpleNamespace(content=r.get("content", ""), tool_calls=r.get("tool_calls", []),
                                         prompt_tokens=1, completion_tokens=1, cost=0.0, latency_ms=1)
    return GW()


class TS:
    schemas = [{"type": "function", "function": {"name": "t", "parameters": {}}}]
    names = ["t"]

    def __init__(self, result=None):
        self.calls = []
        self.result = result or {"http_status": 200, "body": {"ok": True}}

    def dispatch(self, name, args):
        self.calls.append((name, args))
        if name not in self.names:
            return {"error": "unknown_tool", "available": self.names}
        return self.result


def test_multiple_tool_calls_all_executed():
    gw = gw_scripted([
        {"tool_calls": [{"id": "1", "name": "t", "args": {"a": 1}},
                        {"id": "2", "name": "t", "args": {"a": 2}}]},
        {"content": "done"},
    ])
    ts = TS()
    answer, events = run_turn(gw, ts, [{"role": "user", "content": "x"}])
    assert len(ts.calls) == 2
    assert answer == "done"
    assert [e.kind for e in events].count("tool_start") == 2


def test_unknown_tool_name_is_error_event():
    gw = gw_scripted([
        {"tool_calls": [{"id": "1", "name": "nope", "args": {}}]},
        {"content": "给不出答案"},
    ])
    ts = TS()
    answer, events = run_turn(gw, ts, [{"role": "user", "content": "x"}])
    assert any(e.kind == "error" for e in events)
    assert ts.calls == []          # 未知工具不该被派发
    assert answer == "给不出答案"


def test_stops_at_max_steps():
    loop = {"tool_calls": [{"id": "1", "name": "t", "args": {"a": 1}}]}
    gw = gw_scripted([loop])
    ts = TS()
    answer, events = run_turn(gw, ts, [{"role": "user", "content": "x"}], max_steps=3)
    # max_steps 限制的是「带工具的轮次」；到顶后还有一次不带工具的收尾调用
    assert gw.n == 3 + 1
    assert any(e.kind == "limit" for e in events)


def test_repeated_identical_call_is_blocked():
    same = {"tool_calls": [{"id": "1", "name": "t", "args": {"a": 1}}]}
    gw = gw_scripted([same, same, same, {"content": "停"}])
    ts = TS()
    answer, events = run_turn(gw, ts, [{"role": "user", "content": "x"}], max_steps=6)
    assert len(ts.calls) == 1
    assert any(e.kind == "error" and "repeat" in json.dumps(e.payload, ensure_ascii=False) for e in events)


def test_tool_error_is_fed_back_not_raised():
    gw = gw_scripted([
        {"tool_calls": [{"id": "1", "name": "t", "args": {"a": 1}}]},
        {"content": "查到权限不足"},
    ])
    ts = TS(result={"http_status": 403, "body": {"message": "权限不足"}})
    answer, events = run_turn(gw, ts, [{"role": "user", "content": "x"}])
    assert answer == "查到权限不足"
    tool_end = [e for e in events if e.kind == "tool_end"]
    assert tool_end and tool_end[0].payload["http_status"] == 403


def test_reasoning_content_is_echoed_back():
    """DeepSeek 思考模式：带 tool_calls 的 assistant 消息必须把 reasoning_content 回传。

    不回传时第二轮直接 400（The `reasoning_content` in the thinking mode must be
    passed back），线上 2026-11-05 14:24 那次「模型调用失败」就是这么挂的：
    模型一次发了两个 tool_call，下一轮没带 reasoning_content。
    """
    seen: list[list[dict]] = []

    class GW:
        n = 0

        def chat(self, messages, tools=None, temperature=0.2):
            seen.append([dict(m) for m in messages])
            self.n += 1
            if self.n == 1:
                return types.SimpleNamespace(content="", tool_calls=[{"id": "1", "name": "t", "args": {}}],
                                             prompt_tokens=1, completion_tokens=1, cost=0.0, latency_ms=1,
                                             reasoning_content="先看看现有职务")
            return types.SimpleNamespace(content="done", tool_calls=[], prompt_tokens=1, completion_tokens=1,
                                         cost=0.0, latency_ms=1, reasoning_content="")

    run_turn(GW(), TS(), [{"role": "user", "content": "x"}])
    assistant = next(m for m in seen[1] if m.get("role") == "assistant")
    assert assistant.get("reasoning_content") == "先看看现有职务"
    assert assistant["tool_calls"][0]["function"]["name"] == "t"


def test_empty_reasoning_content_is_not_sent():
    """没有思考内容时不要塞一个空字符串（部分兼容实现会对未知字段挑剔）。"""
    seen: list[list[dict]] = []

    class GW:
        n = 0

        def chat(self, messages, tools=None, temperature=0.2):
            seen.append([dict(m) for m in messages])
            self.n += 1
            if self.n == 1:
                return types.SimpleNamespace(content="", tool_calls=[{"id": "1", "name": "t", "args": {}}],
                                             prompt_tokens=1, completion_tokens=1, cost=0.0, latency_ms=1)
            return types.SimpleNamespace(content="done", tool_calls=[], prompt_tokens=1, completion_tokens=1,
                                         cost=0.0, latency_ms=1)

    run_turn(GW(), TS(), [{"role": "user", "content": "x"}])
    assistant = next(m for m in seen[1] if m.get("role") == "assistant")
    assert "reasoning_content" not in assistant


def test_pending_approval_carries_approval_id_to_event():
    """写操作返回 pending_approval 时，tool_end 事件要带上 approval_id / action，
    前端才能在对话框里直接渲染确认卡（否则人得跑去审批中心找单子）。"""
    gw = gw_scripted([
        {"tool_calls": [{"id": "1", "name": "t", "args": {"action": "create"}}]},
        {"content": "等你批准"},
    ])
    ts = TS(result={"status": "pending_approval", "approval_id": 42})
    _, events = run_turn(gw, ts, [{"role": "user", "content": "x"}])
    end = [e for e in events if e.kind == "tool_end"][0]
    assert end.payload["pending_approval"] is True
    assert end.payload["approval_id"] == 42
    assert end.payload["action"] == "create"


def test_thinking_token_exhaustion_falls_back_to_reasoning_summary():
    """思考模型在收尾轮把 max_tokens 耗在 reasoning_content 上导致 content 为空时，不能落空字符串。"""
    class GW:
        def chat(self, messages, tools=None, temperature=0.2, max_tokens_override=None):
            return types.SimpleNamespace(
                content="",
                tool_calls=[],
                prompt_tokens=10,
                completion_tokens=2048,
                cost=0.0,
                latency_ms=1,
                reasoning_content="已查明 jobdriven-demo 服务未监听 9999 端口，根因为演示探针目标未启动。",
            )

    answer, events = run_turn(GW(), TS(), [{"role": "user", "content": "排查告警"}])
    assert "推理摘要" in answer
    assert "jobdriven-demo" in answer
    assert any(e.kind == "answer" and "jobdriven-demo" in e.payload["content"] for e in events)
