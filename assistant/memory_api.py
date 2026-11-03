"""记忆管理接口：/assistant/memory（人可以直接看、加、删模型记的东西）"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from assistant import memory, sessions
from assistant.deps import Principal, current

router = APIRouter(prefix="/assistant/memory", tags=["memory"])


class MemoryIn(BaseModel):
    content: str
    kind: str = "fact"


@router.get("")
def list_memory(limit: int = 20, offset: int = 0,
                auth: tuple[Principal, str] = Depends(current)) -> dict:
    """记忆列表（分页）。记忆本身有 MAX_ITEMS 上限（40），但列表不该一次铺满。"""
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    return {
        "items": memory.list_for(auth[0].sub, limit=limit, offset=offset),
        "total": memory.count_for(auth[0].sub),
    }


@router.post("")
def add_memory(body: MemoryIn, auth: tuple[Principal, str] = Depends(current)) -> dict:
    try:
        mid = memory.add(auth[0].sub, body.content, kind=body.kind, source="page")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"id": mid}


@router.get("/archived")
def archived(limit: int = 20, offset: int = 0,
             auth: tuple[Principal, str] = Depends(current)) -> dict:
    """已归档（软删除）的记忆：不再注入，但可以恢复。支持分页。"""
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    return {
        "items": memory.list_archived(auth[0].sub, limit=limit, offset=offset),
        "total": memory.count_archived(auth[0].sub),
    }


@router.post("/{memory_id}/restore")
def restore_memory(memory_id: int, auth: tuple[Principal, str] = Depends(current)) -> dict:
    try:
        memory.restore(auth[0].sub, memory_id)
    except KeyError:
        raise HTTPException(404, "记忆不存在")
    return {"ok": True}


@router.post("/prune")
def prune_memory(auth: tuple[Principal, str] = Depends(current)) -> dict:
    """按「命中次数 / 是否手动添加 / 新旧」淘汰最没用的记忆。"""
    return {"deleted": memory.prune(auth[0].sub)}


@router.delete("/{memory_id}")
def delete_memory(memory_id: int, auth: tuple[Principal, str] = Depends(current)) -> dict:
    try:
        memory.delete(auth[0].sub, memory_id)
    except KeyError:
        raise HTTPException(404, "记忆不存在")
    return {"ok": True}


@router.delete("")
def clear_memory(auth: tuple[Principal, str] = Depends(current)) -> dict:
    return {"deleted": memory.clear(auth[0].sub)}


@router.get("/sessions")
def my_sessions(limit: int = 20, offset: int = 0,
                auth: tuple[Principal, str] = Depends(current)) -> dict:
    """对话记录分页。以前写死 limit=50，第 51 条起界面上永远看不到。"""
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    return {
        "items": sessions.list_sessions(auth[0].sub, limit=limit, offset=offset),
        "total": sessions.count_sessions(auth[0].sub),
    }


@router.get("/sessions/{session_id}")
def session_messages(session_id: int, limit: int = 30, before_id: int | None = None,
                     auth: tuple[Principal, str] = Depends(current)) -> dict:
    """会话消息：默认取最新 30 条，可用 before_id 往前翻（界面上的「加载更早」）。"""
    owner = sessions.owner_of(session_id)
    if owner is None or owner != auth[0].sub:
        raise HTTPException(404, "会话不存在")
    limit = max(1, min(limit, 200))
    items = sessions.messages(session_id, limit=limit, before_id=before_id)
    total = sessions.count_messages(session_id)
    has_more = bool(items) and sessions.count_messages(session_id, before_id=items[0]["id"]) > 0
    return {"items": items, "total": total, "has_more": has_more}
