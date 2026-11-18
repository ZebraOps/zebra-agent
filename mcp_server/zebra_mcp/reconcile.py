"""写操作记账的对账（outbox drain）。

## 要解决的问题

写操作是两阶段记账：执行前 `begin_call` 落一条 inflight，执行后 `finish_call` 补结果。
但 HTTP 与 PG 没有真正的分布式事务，于是留下一个窗口：

    写入 API 返回 200 → 进程被 kill / 网络断 → finish_call 没跑到

这条 inflight 行会永远停在那里。**它本身不是错的**（"写可能已生效"是事实），
但没人处理它，账就一直对不上：既不敢重放（可能已经生效），也不知道要不要回滚。

## 做法：拿 verify 规则当"事实认定器"

inflight 行里存着完整的 args（params/query/body）。对每一条：

1. 找到该写动作的 verify 规则 → 用存下来的参数跑一次**只读**回查；
2. 回查判定 verified → 说明写确实生效了，把账结为 `done`；
3. 判定 failed → 说明没生效，结为 `unknown`（不自动重放：写操作重放要人决定）；
4. 没有规则 / 回查报错 → 结为 `unknown`，并在 note 里写清原因，交给人工。

**为什么不是自动重试**：重放一次可能部分成功的写（比如发布/删除）比留着一条待人工判断的账
危险得多。对账的职责是"把未知缩小成已知"，不是"替人做决定"。

## 使用

    python -m zebra_mcp.reconcile_cli --minutes 2            # 真跑
    python -m zebra_mcp.reconcile_cli --minutes 2 --dry-run  # 只看会怎么处理
"""
from __future__ import annotations

import json
from typing import Any, Callable


def _split_args(raw: Any) -> tuple[dict, dict, dict]:
    """agent_tool_call.args 的三种存法都要能吃：dict / JSON 字符串 / 空。

    存法不统一是历史原因（MCP 侧写 dict，CLI 侧偶尔写字符串）。
    对账是最后一道兜底，不该因为形状不对就整批放弃。
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = {}
    if not isinstance(raw, dict):
        # 与 dict 分支保持一致：没有 body 就是 None（不是空对象），
        # 否则「没带 body」和「带了一个空 body」在断言里会混为一谈
        return {}, {}, None
    return (raw.get("params") or {}, raw.get("query") or {}, raw.get("body"))


def reconcile_once(*, store, registry: dict, rules: dict,
                   verify_fn: Callable[..., dict], older_than_minutes: int = 2,
                   dry_run: bool = False) -> list[dict]:
    """对账一轮。返回每一行的处理结论（便于 CLI 打印与测试断言）。"""
    rows = store.pending_writes(older_than_minutes)
    out: list[dict] = []
    for row in rows:
        tool, action = row.get("tool"), row.get("action")
        params, query, body = _split_args(row.get("args"))
        rule = (rules or {}).get((tool, action))

        if rule is None:
            decision = {"id": row.get("id"), "tool": tool, "action": action,
                        "exec_state": "unknown",
                        "note": "对账：该写动作没有验证规则，无法判断是否生效，需人工核对"}
        else:
            try:
                vr = verify_fn(rule, registry, params, body, query)
            except Exception as exc:                  # noqa: BLE001
                vr = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
            status = (vr or {}).get("status")
            if status == "verified":
                decision = {"id": row.get("id"), "tool": tool, "action": action,
                            "exec_state": "done",
                            "note": "对账：回查验证通过，写操作确实已生效"}
            else:
                decision = {"id": row.get("id"), "tool": tool, "action": action,
                            "exec_state": "unknown",
                            "note": f"对账：回查未通过（{status}），可能未生效，需人工核对："
                                    f"{(vr or {}).get('detail', '')[:200]}"}

        if not dry_run:
            store.resolve_write(row.get("id"), exec_state=decision["exec_state"],
                                note=decision["note"])
        out.append(decision)
    return out
