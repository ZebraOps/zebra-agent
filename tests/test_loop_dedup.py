"""写操作之后必须能回查：去重不能把「执行完核对」也拦掉。

真实事故（会话 386）：小马执行完 2 张创建单，想再拉一次组织树和审批台账核对，
撞上「同样的调用刚刚已经做过，换个思路或直接回答」，只能在答复里写「这环未复核」。
"""
import types

from assistant.loop import run_turn


def gw_scripted(responses):
    class GW:
        def __init__(self):
            self.n = 0

        def chat(self, messages, tools=None, temperature=0.2):
            r = responses[min(self.n, len(responses) - 1)]
            self.n += 1
            return types.SimpleNamespace(content=r.get("content", ""), tool_calls=r.get("tool_calls", []),
                                         prompt_tokens=1, completion_tokens=1, cost=0.0, latency_ms=1,
                                         reasoning_content="")
    return GW()


class TS:
    schemas = [{"type": "function", "function": {"name": "t", "parameters": {}}}]
    names = ["t"]

    def __init__(self, result=None):
        self.calls = []
        self.result = result or {"http_status": 200, "body": {"ok": True}}

    def dispatch(self, name, args):
        self.calls.append((name, args))
        return self.result


def test_repeat_read_is_blocked_before_write():
    """没有任何写操作 → 重复读仍然拦（防止模型空转）。"""
    gw = gw_scripted([
        {"tool_calls": [{"id": "1", "name": "t", "args": {"action": "list"}}]},
        {"tool_calls": [{"id": "2", "name": "t", "args": {"action": "list"}}]},
        {"content": "done"},
    ])
    ts = TS()
    _, events = run_turn(gw, ts, [{"role": "user", "content": "x"}])
    assert len(ts.calls) == 1
    assert any(e.kind == "error" and e.payload.get("reason") == "repeat_call_blocked" for e in events)


def test_repeat_read_allowed_after_successful_write():
    """写成功之后 → 去重记录清空，同样的读可以再跑一次做回查。"""
    gw = gw_scripted([
        # 1：先读一次
        {"tool_calls": [{"id": "1", "name": "t", "args": {"action": "list"}}]},
        # 2：写（带 approval_id）
        {"tool_calls": [{"id": "2", "name": "t",
                         "args": {"action": "create", "approval_id": 180}}]},
        # 3：再读一次同样的 —— 必须被允许
        {"tool_calls": [{"id": "3", "name": "t", "args": {"action": "list"}}]},
        {"content": "done"},
    ])
    ts = TS()
    _, events = run_turn(gw, ts, [{"role": "user", "content": "x"}])
    assert [c[1].get("action") for c in ts.calls] == ["list", "create", "list"]
    assert not any(e.kind == "error" and e.payload.get("reason") == "repeat_call_blocked" for e in events)


def test_failed_write_does_not_clear_dedup():
    """写失败（非 2xx）不清去重，避免模型借失败反复重试同一调用。"""
    gw = gw_scripted([
        {"tool_calls": [{"id": "1", "name": "t", "args": {"action": "list"}}]},
        {"tool_calls": [{"id": "2", "name": "t",
                         "args": {"action": "create", "approval_id": 999}}]},
        {"tool_calls": [{"id": "3", "name": "t", "args": {"action": "list"}}]},
        {"content": "done"},
    ])
    ts = TS(result={"http_status": 500, "body": {"message": "boom"}})
    run_turn(gw, ts, [{"role": "user", "content": "x"}])
    # 写失败 → 去重没清 → 第三步的重复读被拦
    assert len(ts.calls) == 2
