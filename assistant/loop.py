"""tool-calling loop：模型 ↔ 工具面之间的那一层。

四条防护（每条都有测试）：
1. 一次返回多个 tool_call → 全部执行，而不是只跑第一个
2. 模型编造工具名 → 不派发，回一条明确错误给模型
3. max_steps → 到顶就停，并把已查到的东西整理成答案
4. 同参数重复调用 → 拦掉，避免烧钱的死循环

它不是 agent 框架：没有 plan/reflect 子循环，没有多 agent，没有记忆压缩。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable

MAX_RESULT_CHARS = 4000
MAX_CALLS_PER_STEP = 8        # 模型一次最多返回多少个 tool_call 被执行


@dataclass
class Event:
    kind: str                    # tool_start / tool_end / answer / error / limit
    payload: dict = field(default_factory=dict)


def _short(obj) -> str:
    text = json.dumps(obj, ensure_ascii=False) if not isinstance(obj, str) else obj
    return text if len(text) <= MAX_RESULT_CHARS else text[:MAX_RESULT_CHARS] + "…[截断]"


def run_turn(gw, toolset, messages: list[dict], max_steps: int = 10,
             emit: Callable[[Event], None] | None = None) -> tuple[str, list[Event]]:
    events: list[Event] = []

    def fire(kind: str, **payload) -> None:
        ev = Event(kind, payload)
        events.append(ev)
        if emit:
            emit(ev)

    convo = list(messages)
    seen: set[str] = set()
    answer = ""

    for step in range(max_steps):
        try:
            result = gw.chat(convo, tools=toolset.schemas)
        except Exception as exc:                     # noqa: BLE001 - 模型层失败也要给可读结果
            fire('error', reason='model_failed', detail=str(exc)[:300], step=step)
            # 细节进事件（给排障看），给用户的只有一句人话，避免把上游 key/URL 带出去
            answer = '模型调用失败，请检查模型配置（详情见本次 trace 的 error 事件）。'
            fire('answer', content=answer)
            return answer, events
        calls = (result.tool_calls or [])[:MAX_CALLS_PER_STEP]

        if not calls:
            answer = result.content or ""
            fire("answer", content=answer)
            return answer, events

        # 把助手的这次表态（含 tool_calls）写回上下文，模型才知道自己刚要求了什么。
        # DeepSeek 思考模式要求把 reasoning_content 一起带回去，否则下一轮 400。
        assistant_turn: dict = {
            "role": "assistant",
            "content": result.content or "",
            "tool_calls": [
                {"id": c["id"] or f"call_{step}_{i}", "type": "function",
                 "function": {"name": c["name"], "arguments": json.dumps(c["args"], ensure_ascii=False)}}
                for i, c in enumerate(calls)
            ],
        }
        if getattr(result, "reasoning_content", ""):
            assistant_turn["reasoning_content"] = result.reasoning_content
        convo.append(assistant_turn)

        for i, call in enumerate(calls):
            name, args = call.get('name', ''), call.get('args') or {}
            call_id = call.get('id') or f'call_{step}_{i}'
            fingerprint = f"{name}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}"

            if name not in toolset.names:
                fire("error", reason="unknown_tool", tool=name, step=step)
                convo.append({"role": "tool", "tool_call_id": call_id,
                              "content": _short({"error": f"没有这个工具：{name}",
                                                 "available": list(toolset.names)})})
                continue

            if fingerprint in seen:
                fire("error", reason="repeat_call_blocked", tool=name, step=step)
                convo.append({"role": "tool", "tool_call_id": call_id,
                              "content": _short({"error": "同样的调用刚刚已经做过，换个思路或直接回答"})})
                continue
            seen.add(fingerprint)

            fire("tool_start", tool=name, args=args, step=step)
            out = toolset.dispatch(name, args)
            status = out.get("http_status") if isinstance(out, dict) else None
            payload = dict(tool=name, http_status=status, step=step,
                           error=out.get("error") if isinstance(out, dict) else None)
            # 写操作没带 approval_id 时会先建审批单并返回 pending_approval：
            # 把 approval_id 带到事件里，前端才能在对话框里直接给出一张确认卡，
            # 不用人再跑去审批中心找这张单子。
            if isinstance(out, dict) and out.get("status") == "pending_approval":
                payload["pending_approval"] = True
                payload["approval_id"] = out.get("approval_id")
                payload["action"] = args.get("action") if isinstance(args, dict) else None
            fire("tool_end", **payload)
            convo.append({"role": "tool", "tool_call_id": call_id, "content": _short(out)})

            # 真的写成功了 → 清掉去重记录。写之后必须能重新读同一条数据来核对，
            # 否则「执行完回查」会撞上「同样的调用刚刚已经做过」，验证做不下去。
            if isinstance(args, dict) and args.get("approval_id") and isinstance(status, int) \
                    and 200 <= status < 300:
                seen.clear()

    # 到顶：给模型最后一次不带工具的机会，把已查到的东西说清楚
    fire("limit", steps=max_steps)
    closing = convo + [{"role": "user", "content":
                        "已达到本轮工具调用上限。请只依据上面已经查到的结果回答，"
                        "说明还缺什么信息，不要再调用工具。"}]
    try:
        final = gw.chat(closing, tools=None)
        answer = final.content or ""
    except Exception as exc:            # noqa: BLE001 - 收尾失败也要有可读结果
        answer = f"达到工具调用上限，且收尾失败：{exc}"
    fire("answer", content=answer, limited=True)
    return answer, events
