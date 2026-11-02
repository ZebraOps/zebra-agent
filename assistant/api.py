"""小马对话接口（SSE）。

一次请求的事件序列：
  session  → (tool_start → tool_end)*  → answer → done
流式只在「事件」层面，不做 token 级流式（N1 刻意简化，见计划）。
"""
from __future__ import annotations

import json
import os
import uuid
from typing import Iterator

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from agent_api.auth import Principal, principal_from_header
from assistant import sessions
from assistant.context import build_messages
from assistant.loop import run_turn
from assistant.modelgw import ModelGateway
from assistant.tools import build_toolset

GATEWAY = os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121")

app = FastAPI(title="小马 · ZebraOps 运维助手", version="0.1.0")


class ChatIn(BaseModel):
    message: str
    session_id: int | None = None
    page_ctx: dict | None = None


def current(authorization: str | None = Header(default=None)) -> tuple[Principal, str]:
    """校验 JWT 与 agent:read 权限，同时把原始 token 交出去（工具调用要用它）。"""
    p = principal_from_header(authorization)
    if not p.has("agent:read"):
        raise HTTPException(403, "缺少权限点 agent:read")
    token = (authorization or "").split(" ", 1)[1].strip()
    return p, token


def build_model() -> ModelGateway:
    from assistant.model_cli import default_config
    return ModelGateway(default_config(), recorder=lambda rec: None)


def build_toolset_for(principal: Principal, token: str):
    return build_toolset(GATEWAY, token, allow_write=False,
                         actor=f"xiaoma:{principal.name or principal.sub}")


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/assistant/sessions")
def list_sessions(auth: tuple[Principal, str] = Depends(current)) -> dict:
    principal = auth[0]
    return {"items": sessions.list_sessions(principal.name or principal.sub)}


@app.get("/assistant/sessions/{session_id}/messages")
def session_messages(session_id: int, authorization: str | None = Header(default=None)) -> dict:
    principal_from_header(authorization)
    return {"items": sessions.messages(session_id)}


@app.post("/assistant/chat")
def chat(body: ChatIn, auth: tuple[Principal, str] = Depends(current)) -> StreamingResponse:
    principal, token = auth
    trace_id = f"xm-{uuid.uuid4().hex[:12]}"

    def stream() -> Iterator[str]:
        session_id = body.session_id
        if session_id is None:
            session_id = sessions.create(principal.name or principal.sub, body.page_ctx,
                                         title=body.message[:40])
        yield _sse("session", {"session_id": session_id, "trace_id": trace_id})

        sessions.append(session_id, "user", body.message)
        history = sessions.history(session_id, limit=16)

        def recorder(rec: dict) -> None:
            try:
                sessions.record_llm_call(rec, trace_id, session_id)
            except Exception:                      # noqa: BLE001 - 审计失败不阻断对话
                pass

        try:
            gw = build_model()
            gw.recorder = recorder
            toolset = build_toolset_for(principal, token)
            messages = build_messages("", body.page_ctx, history, body.message)

            def emit(ev) -> None:
                pass                                   # 事件由 run_turn 的返回值统一发

            answer, events = run_turn(gw, toolset, messages, emit=emit)
            for ev in events:
                if ev.kind in ("tool_start", "tool_end", "error", "limit"):
                    yield _sse(ev.kind, ev.payload)

            sessions.append(session_id, "assistant", answer)
            sessions.touch_title(session_id, body.message[:40])
            yield _sse("answer", {"content": answer})
            yield _sse("done", {"session_id": session_id, "trace_id": trace_id})
        except Exception as exc:                   # noqa: BLE001 - 一定要让前端收到可读错误
            yield _sse("error", {"detail": str(exc)[:500]})
            yield _sse("done", {"session_id": session_id, "trace_id": trace_id, "ok": False})

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
