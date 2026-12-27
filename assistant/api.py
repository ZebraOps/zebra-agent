"""小马对话接口（SSE）。

一次请求的事件序列：
  session  → (tool_start → tool_end)*  → answer → done

事件是真的边跑边推：run_turn 通过 emit 回调把事件塞进队列，生成器立刻 yield 出去，
所以前端能看到「正在调用 cicd_k8s…」，而不是等答案生成完才一次性出现。
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
import uuid
from pathlib import Path
from typing import Iterator

import httpx
from . import platform_config
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from agent_api.auth import RBAC_BASE, Principal
from assistant.deps import current
from assistant import sessions
from assistant.context import build_messages
from assistant.loop import run_turn
from assistant import files as _files
from assistant.modelgw import ModelGateway
from assistant import capability, memory, titles
from assistant.tools import build_toolset
from mcp_server.zebra_mcp.registry import ROOT
from mcp_server.zebra_mcp.store import Store

log = logging.getLogger("xiaoma")

GATEWAY = os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121")

app = FastAPI(title="小马 · ZebraOps 运维助手", version="0.1.0")

# Prometheus 指标（/metrics，仅本机 127.0.0.1 可达）
from zebra_metrics import setup_metrics  # noqa: E402

setup_metrics(app, "zebra-xiaoma")

from assistant.model_api import router as model_router          # noqa: E402
from assistant.capability_api import router as cap_router       # noqa: E402
from assistant.mcp_api import router as mcp_router              # noqa: E402
from assistant.memory_api import router as memory_router        # noqa: E402

app.include_router(model_router)
app.include_router(cap_router)
app.include_router(mcp_router)
app.include_router(memory_router)


class ChatIn(BaseModel):
    message: str
    session_id: int | None = None
    page_ctx: dict | None = None
    allow_write: bool = True         # 默认暴露写动作；能不能真执行仍由 RBAC + 人工审批决定
    # 指定这一轮用哪个模型（/assistant/models 里的 id）；留空走默认模型
    model_id: int | None = None
    # 本轮引用的附件 id（先 POST /assistant/files 上传拿到的）
    attachments: list[str] | None = None
    # 回答长度的档位（小马输入框的「低/中/高」）：低 1024 / 中 2048 / 高 4096
    # 只影响 max_tokens，不影响模型选择；范围外一律夹紧，防止某些模型被设成 0 直接空答
    max_tokens: int | None = None


def build_model(model_id: int | None = None, max_tokens: int | None = None) -> ModelGateway:
    """构建模型网关：给了 model_id 就用那一个，否则用库里的默认模型。

    小马面板上能切模型之后，标题摘要这类后台调用仍然走默认模型（不传 id），
    别让「切了 A 模型」把后台摘要也带偏。
    """
    from assistant.model_cli import config_for, default_config
    cfg = config_for(model_id) if model_id else default_config()
    apply_max_tokens(cfg, max_tokens)
    return ModelGateway(cfg, recorder=lambda rec: None)


def apply_max_tokens(cfg, max_tokens: int | None):
    """把「低/中/高」档位落到 max_tokens 上（夹在 256~8192）。"""
    if not max_tokens:
        return cfg
    cfg.max_tokens = max(256, min(int(max_tokens), 8192))
    return cfg


def _is_param_seg(seg: str) -> bool:
    return (seg.startswith("{") and seg.endswith("}") and len(seg) > 2) or (
        seg.startswith(":") and len(seg) > 1
    )


def _uri_matches(pattern: str, path: str) -> bool:
    """与网关 hasPermission 对齐：精确匹配、末尾 * 前缀通配、{param}/:param 按段通配。"""
    if not pattern:
        return False
    if pattern == path:
        return True
    if pattern.endswith("*") and path.startswith(pattern[:-1]):
        return True
    pat_segs = pattern.split("/")
    path_segs = path.split("/")
    if len(pat_segs) != len(path_segs):
        return False
    if not any(_is_param_seg(s) for s in pat_segs):
        return False
    for ps, ts in zip(pat_segs, path_segs):
        if ps == ts:
            continue
        if _is_param_seg(ps) and ts != "":
            continue
        return False
    return True


def _subjects_for(principal: Principal) -> list[str]:
    """提取用户主体列表（user:<sub> + role:<角色名>），使 role:* 能力绑定生效。"""
    subs = [f"user:{principal.sub}"]
    roles_field = (principal.perms or {}).get("roles")
    if isinstance(roles_field, dict):
        role_list = roles_field.get("data") or []
    elif isinstance(roles_field, (list, tuple, set)):
        role_list = list(roles_field)
    else:
        role_list = []
    for r in role_list:
        if isinstance(r, dict):
            r = r.get("role_name") or r.get("name") or ""
        name = str(r or "").strip()
        if name and f"role:{name}" not in subs:
            subs.append(f"role:{name}")
    return subs


def make_perm_checker(token: str):
    """写操作预检：拿调用者自己的 token 问 RBAC「你能不能调这个 method+uri」。

    复核口径与网关一致（RBAC 返回的是 [{method, uri}] 而不是权限名），
    60 秒缓存，一轮对话里只问一次，避免每次写都多打一个请求。
    """
    cache: dict = {"at": 0.0, "fns": [], "all": False}

    def check(perm: str, method: str, path: str) -> bool:
        now = time.time()
        if now - cache["at"] > 60:
            try:
                r = httpx.get(f"{RBAC_BASE}/api/authorization",
                              headers={"Authorization": f"Bearer {token}"}, timeout=5)
                if r.status_code != 200:
                    log.warning("写操作预检拿不到权限（HTTP %s），放行交给网关兜底", r.status_code)
                    return True
                perms = (r.json() or {}).get("data", {}).get("permissions") or {}
                cache.update(at=now, fns=perms.get("functions") or [], all=bool(perms.get("all")))
            except Exception as exc:                        # noqa: BLE001
                log.warning("写操作预检异常（%s），放行交给网关兜底", exc)
                return True
        if cache["all"]:
            return True
        want_method = (method or "").upper()
        for f in cache["fns"]:
            uri = (f.get("uri") or "") if isinstance(f, dict) else str(f)
            raw_m = f.get("method") if isinstance(f, dict) else "*"
            m = (raw_m if raw_m is not None else "*").strip().upper()
            if m in ("*", "", want_method) and _uri_matches(uri, path):
                return True
        return False

    return check


def build_toolset_for(principal: Principal, token: str, trace_id: str | None = None,
                      skills: list[dict] | None = None,
                      on_skill=None, session_id: int | None = None,
                      external_servers: list[dict] | None = None,
                      allow_write: bool = True, memory_user: str | None = None):
    return build_toolset(GATEWAY, token, allow_write=allow_write, trace_id=trace_id,
                         actor=f"xiaoma:{principal.name or principal.sub}",
                         subjects=_subjects_for(principal),
                         skills=skills, on_skill=on_skill, session_id=session_id,
                         external_servers=external_servers,
                         memory_user=memory_user,
                         stat_actor=principal.sub,
                         can_invoke=make_perm_checker(token))


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/health")
def health() -> dict:
    # allow_write 决定写动作会不会下发给模型（仍要过 dry-run + 审批）
    from mcp_server.zebra_mcp.registry import ALLOW_WRITE
    return {"status": "ok", "allow_write": ALLOW_WRITE}


class ResumeIn(BaseModel):
    session_id: int
    approval_id: int | None = None
    # 一轮里模型可能提了好几张写单（比如建门禁 + 绑角色）。
    # 人在对话框里只点一次「全部批准」，这里一次性把已批准的号都交给它，别再让他逐张点。
    approval_ids: list[int] | None = None
    # 续跑也要带页面路径：工具面按页面收窄，不带就等于这轮退回全集（多花 ~2.6k tokens）
    page_ctx: dict | None = None


@app.post("/assistant/resume")
def resume(body: ResumeIn, auth: tuple[Principal, str] = Depends(current)) -> StreamingResponse:
    """审批通过后自动把小马叫回来执行。

    产品上的教训：批准了但没人告诉小马，写入就永远停在 approved —— 这不是用户的问题。
    """
    ids = list(body.approval_ids or [])
    if body.approval_id is not None and body.approval_id not in ids:
        ids.insert(0, body.approval_id)
    if not ids:
        raise HTTPException(400, "没有要执行的审批单")
    if len(ids) == 1:
        ask = f"审批单 {ids[0]} 已由人工批准，请核对后带 approval_id={ids[0]} 执行，执行完汇报验证结果。"
    else:
        joined = "、".join(str(i) for i in ids)
        ask = (f"审批单 {joined} 都已由人工一次性批准。请按顺序逐个带对应 approval_id 执行，"
               f"每执行一个就回查结果；全部做完再统一汇报，不要跳过任何一张。")
    write_ok, _ = platform_config.write_enabled(True)
    return chat(ChatIn(
        message=ask,
        session_id=body.session_id,
        allow_write=write_ok,
        # 续跑沿用发起时那一页的上下文；没带就退回全集（多花 ~2.6k tokens，不影响正确性）
        page_ctx=body.page_ctx or {"path": "/agent/approvals"},
    ), auth)


@app.get("/assistant/sessions")
def list_sessions(auth: tuple[Principal, str] = Depends(current)) -> dict:
    return {"items": sessions.list_sessions(auth[0].sub)}


@app.get("/assistant/sessions/{session_id}/messages")
def session_messages(session_id: int, auth: tuple[Principal, str] = Depends(current)) -> dict:
    owner = sessions.owner_of(session_id)
    # 不区分「不存在」与「不是你的」：统一 404，避免拿 id 探测别人有没有会话
    if owner is None or owner != auth[0].sub:
        raise HTTPException(404, "会话不存在")
    return {"items": sessions.messages(session_id)}


@app.get("/assistant/tool-stats")
def tool_stats_api(limit: int = 10,
                   auth: tuple[Principal, str] = Depends(current)) -> dict:
    """当前用户最近调用最多的工具——预装就是按这个榜取前 3 个。"""
    from assistant import tool_stats
    return {"items": tool_stats.summary(auth[0].sub, limit=limit),
            "note": "只统计真正执行到的业务工具；元工具与失败的调用不计"}

@app.post("/assistant/files")
async def upload_file(file: UploadFile = File(...),
                      auth: tuple[Principal, str] = Depends(current)) -> dict:
    """上传一个文本类文件，作为下一轮对话的上下文。

    返回 {id, name, size, chars, truncated}；前端拿着 id 放进 /assistant/chat 的 attachments。
    只保留 1 小时（进程内），重启即失效——这是刻意的：运维上传的日志是一次性的。
    """
    data = await file.read()
    try:
        meta = _files.save(file.filename or "upload.txt", data, owner=auth[0].sub)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return meta


@app.post("/assistant/chat")
def chat(body: ChatIn, auth: tuple[Principal, str] = Depends(current)) -> StreamingResponse:
    principal, token = auth
    trace_id = f"xm-{uuid.uuid4().hex[:12]}"

    def stream() -> Iterator[str]:
        session_id = body.session_id
        if session_id is not None:
            owner = sessions.owner_of(session_id)
            if owner is None or owner != principal.sub:
                yield _sse("error", {"detail": "会话不存在"})
                yield _sse("done", {"ok": False})
                return
        else:
            # 标题先留空，等第一轮问答结束由后台摘要补上（失败就退回首条消息）
            session_id = sessions.create(principal.sub, body.page_ctx, title="")

        yield _sse("session", {"session_id": session_id, "trace_id": trace_id})

        audit_log = Path(os.environ.get("ZEBRA_AUDIT_LOG", ROOT / "logs" / "tool_calls.jsonl"))
        actor = f"xiaoma:{principal.name or principal.sub}"
        with Store(audit_log, actor=actor, trace_id=trace_id) as store:
            store.session_id = session_id
            store.open_trace(session_id=session_id, agent_identity="xiaoma", goal=body.message[:200])

        # 本轮用量（一次对话可能有多次模型调用：工具往返每次都算），
        # 在 recorder 里累加，stream 结束时以 usage 事件发给前端。
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "cost": 0.0,
                 "calls": 0, "latency_ms": 0, "fallback_from": "", "fallback_to": ""}

        def recorder(rec: dict) -> None:
            try:
                sessions.record_llm_call(rec, trace_id, session_id)
            except Exception:                          # noqa: BLE001
                log.exception("写 agent_llm_call 失败（trace=%s）", trace_id)
            # token 已经花出去了，写库失败也照算
            usage["prompt_tokens"] += int(rec.get("prompt_tokens") or 0)
            usage["completion_tokens"] += int(rec.get("completion_tokens") or 0)
            usage["cost"] += float(rec.get("cost") or 0)
            usage["latency_ms"] += int(rec.get("latency_ms") or 0)
            usage["calls"] += 1
            if rec.get("status") == "ok" and rec.get("fallback_from"):
                usage["fallback_from"] = str(rec["fallback_from"])
                usage["fallback_to"] = str(rec.get("model") or "")

        try:
            history = sessions.history(session_id, limit=16)      # 先取历史
            # 附件正文只喂给模型，不落进会话历史（历史会被反复回灌，几万字日志会把上下文吃干）
            file_block = _files.render(body.attachments, owner=principal.sub)
            attached = _files.names(body.attachments, owner=principal.sub)
            persisted = body.message
            if attached:
                persisted += chr(10) + chr(10) + "[附件] " + "、".join(attached)
            sessions.append(session_id, "user", persisted)         # 再落库，避免自己重复进 prompt

            gw = build_model(body.model_id, body.max_tokens) if (body.model_id or body.max_tokens) else build_model()
            gw.recorder = recorder

            # 技能：可见集合（启用 + 绑定）→ 按问题选一个预载 → 其余留给 load_skill
            subjects = _subjects_for(principal)
            skills = capability.visible_skills(subjects)
            preloaded = capability.pick_skills(body.message, skills, limit=1)
            for sk in preloaded:
                try:
                    capability.record_skill_use(sk["name"], session_id=session_id,
                                                trace_id=trace_id, how="preload",
                                                actor=principal.name or principal.sub)
                except Exception:                      # noqa: BLE001
                    log.exception("记录技能使用失败（%s）", sk["name"])

            def on_skill(name: str) -> None:
                capability.record_skill_use(name, session_id=session_id, trace_id=trace_id,
                                            how="tool", actor=principal.name or principal.sub)

            # 平台开关 + 预算配额熔断保护：超预算且开启熔断时强制收口为只读并优先切备选低成本模型
            write_ok, write_block_reason = platform_config.write_enabled(bool(body.allow_write))
            budget_downgrade_note = ""
            try:
                from assistant.billing import billing_summary
                bs = billing_summary(trigger_alert_if_exceeded=True)
                binfo = bs.get("budget") or {}
                if binfo.get("exceeded") and binfo.get("exceed_readonly"):
                    write_ok = False
                    write_block_reason = f"{binfo.get('reason')}，已自动熔断为只读保护模式"
                    if gw.cfg.fallback is not None:
                        primary_name = gw.cfg.model
                        gw.cfg = apply_max_tokens(gw.cfg.fallback, body.max_tokens)
                        gw._client.base_url = gw.cfg.base_url
                        gw._client.api_key = gw.cfg.api_key or "not-needed"
                        budget_downgrade_note = f"> 💰 预算熔断保护：{binfo.get('reason')}，本轮已自动切换至备选低成本模型 `{gw.cfg.model}`（原 `{primary_name}`）并限制为只读模式。\n\n"
            except Exception:                          # noqa: BLE001
                pass
            try:
                from assistant.mcp_admin import enabled_servers
                external = enabled_servers(allow_write=False)
            except Exception:                          # noqa: BLE001 - 注册表读不到不该挡住对话
                external = []
            toolset = build_toolset_for(principal, token, trace_id=trace_id, skills=skills,
                                        on_skill=on_skill, session_id=session_id,
                                        external_servers=external,
                                        allow_write=write_ok,
                                        memory_user=principal.sub)
            # 工具面按需加载（三档）：
            #   ① 页面域认得出 → 直接装该域（多数场景零额外往返）
            #   ② 认不出（首页 /home 等）→ 最小集 + 目录，靠 load_tools 按需加挂
            #   ③ 上一轮 load 过的工具 → 按会话记忆补回来（工具集每轮重建）
            # 全量 48 个 schema ≈ 4.1 万字符 / 1.38 万 tokens，是固定开销的大头。
            if hasattr(toolset, "set_minimal"):
                try:
                    from assistant.tools import apply_session_loads, domain_for_path
                    dom = domain_for_path((body.page_ctx or {}).get("path"))
                    if dom:
                        toolset.set_focus(dom)
                        mode = toolset.respect_budget()      # 整域太大也退最小集，靠目录 + load_tools
                        log.info("工具面：页面域=%s %s", dom, mode)
                    else:
                        toolset.set_minimal()
                    added = apply_session_loads(toolset)
                    if added:
                        log.info("按会话记忆补挂工具 %s 个: %s", len(added), ",".join(added))
                    # 按历史频次预装 2-3 个常用工具：省掉一次 load_tools 往返
                    hot = toolset.preload_hot(limit=3)
                    if hot:
                        log.info("预装热工具 %s 个: %s", len(hot), ",".join(hot))
                except Exception:                          # noqa: BLE001 - 加载失败退到最小集
                    log.exception("工具面按需加载失败，本轮退回最小集")
                    toolset.set_minimal()
            if preloaded:
                yield _sse("skill", {"preloaded": [sk["name"] for sk in preloaded],
                                     "available": [sk["name"] for sk in skills]})
            user_msg = (file_block + chr(10) + chr(10) + body.message) if file_block else body.message
            messages = build_messages("", body.page_ctx, history, user_msg,
                                      skills=skills, preloaded=preloaded)
            # 未加载工具的目录：让模型知道「有什么」，但不付参数定义的 token
            if hasattr(toolset, "catalog_block"):
                try:
                    catalog_text = toolset.catalog_block()
                    if catalog_text:
                        messages[0]["content"] += chr(10) + chr(10) + catalog_text + chr(10)
                except Exception:                          # noqa: BLE001 - 目录失败不影响对话
                    log.exception("工具目录拼装失败")

            # 跨会话记忆：直接追加到 system（模型看不到表，只能看到这段文字）
            mem_text, mem_ids = memory.prompt_block(principal.sub)
            if mem_text:
                messages[0]["content"] += chr(10) + mem_text + chr(10)
                try:
                    memory.bump_hits(principal.sub, mem_ids)
                except Exception:                      # noqa: BLE001
                    log.exception("记忆命中计数失败")
            if body.allow_write and not write_ok:
                # 用户勾了「允许写」但平台开关关着：别让模型以为自己在写模式，
                # 又别说「没有工具」了事——把真实原因写进上下文，用户才知道该去哪打开
                messages[0]["content"] += (
                    chr(10) + "【本轮为只读】" + chr(10)
                    + f"- {write_block_reason}" + chr(10)
                    + "- 如果用户要求写操作，请直接说明这个原因并给出开启位置，不要尝试调用写工具。" + chr(10))

            if body.allow_write and write_ok:
                messages[0]["content"] += (
                    chr(10) + "【当前为写模式】" + chr(10)
                    + "- 写操作分两步：先 dry_run=true 说明影响；再不带 approval_id 调用一次，生成待审批单。" + chr(10)
                    + "- 只有用户明确说「审批单 N 已批准」时，才带 approval_id=N 真正执行；永远不要自己声称已批准。" + chr(10)
                    + "- 写操作的 body 必须**先 get_one 拿到现值，把全部必填字段补全**，只改要改的那个字段，"
                      "不要只传改动项（后端是多字段整体更新，缺字段会写坏数据）。" + chr(10))

            q: queue.Queue = queue.Queue()
            done_marker = object()
            holder: dict = {}

            def emit(ev) -> None:
                q.put(ev)

            def worker() -> None:
                try:
                    answer, _events = run_turn(gw, toolset, messages, emit=emit)
                    if usage.get("fallback_from"):
                        answer = (
                            f"> ⚡ 主模型 `{usage['fallback_from']}` 响应异常（重试后仍失败），"
                            f"本轮已自动降级至备选模型 `{usage['fallback_to']}` 完成回答。\n\n{answer}"
                        )
                    elif budget_downgrade_note:
                        answer = budget_downgrade_note + answer
                    # 落库放在 worker 里，不要放在生成器里：浏览器中途断流时生成器会被
                    # 关掉（GeneratorExit），放外面就会丢答案，用户只能看到「没有回音」。
                    calls = [ev.payload for ev in _events if ev.kind == "tool_start"]
                    sessions.append(session_id, "assistant", answer, tool_calls=calls or None,
                                    tokens=usage["prompt_tokens"] + usage["completion_tokens"],
                                    usage=usage)
                    holder["result"] = (answer, _events)
                    if not sessions.title_of(session_id):       # 只给新会话起一次
                        titles.summarize_async(build_model, session_id, body.message, answer,
                                               sessions.touch_title)
                except Exception as exc:               # noqa: BLE001
                    holder["error"] = exc
                finally:
                    q.put(done_marker)

            threading.Thread(target=worker, daemon=True).start()

            while True:
                item = q.get()
                if item is done_marker:
                    break
                if getattr(item, "kind", "") == "answer":
                    continue                           # 答案最后统一发，避免重复
                yield _sse(item.kind, item.payload)

            if "error" in holder:
                raise holder["error"]

            answer, events = holder["result"]
            yield _sse("answer", {"content": answer})
            yield _sse("usage", usage)
            yield _sse("done", {"session_id": session_id, "trace_id": trace_id})
        except Exception:                              # noqa: BLE001
            log.exception("小马对话失败（trace=%s）", trace_id)
            yield _sse("error", {"detail": f"内部错误，trace={trace_id}"})
            yield _sse("done", {"session_id": session_id, "trace_id": trace_id, "ok": False})

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


if __name__ == "__main__":                             # python -m assistant.api
    import uvicorn
    uvicorn.run(app, host=os.environ.get("ZEBRA_ASSISTANT_HOST", "127.0.0.1"),
                port=int(os.environ.get("ZEBRA_ASSISTANT_PORT", "4126")))
