"""能力管理接口：MCP 工具 / Skill 的启停与绑定。

权限：读用 agent:read，写用 agent:capability:write。
注意：这里控制的是「模型能看到什么」，真正的授权仍在网关 + RBAC —— 两道都要过。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from agent_api.auth import Principal
from assistant import capability
from assistant.deps import current

router = APIRouter(prefix="/assistant/capabilities", tags=["capabilities"])


class Toggle(BaseModel):
    enabled: bool


class BindingIn(BaseModel):
    subject: str
    kind: str
    target: str
    allowed: bool = True
    note: str = ""


def _need_write(auth: tuple[Principal, str] = Depends(current)) -> Principal:
    principal = auth[0]
    if not principal.has("agent:capability:write"):
        raise HTTPException(403, "缺少权限点 agent:capability:write")
    return principal


@router.get("/tools")
def list_tools(auth: tuple[Principal, str] = Depends(current)) -> dict:
    return {"items": capability.list_tools()}


@router.patch("/tools/{name}")
def toggle_tool(name: str, body: Toggle, _: Principal = Depends(_need_write)) -> dict:
    try:
        capability.set_tool_enabled(name, body.enabled)
    except KeyError:
        raise HTTPException(404, f"工具不存在：{name}")
    return {"ok": True}


@router.get("/skills")
def list_skills(auth: tuple[Principal, str] = Depends(current)) -> dict:
    return {"items": capability.list_skills()}


@router.patch("/skills/{name}")
def toggle_skill(name: str, body: Toggle, _: Principal = Depends(_need_write)) -> dict:
    try:
        capability.set_skill_enabled(name, body.enabled)
    except KeyError:
        raise HTTPException(404, f"skill 不存在：{name}")
    return {"ok": True}


@router.post("/sync")
def sync(_: Principal = Depends(_need_write)) -> dict:
    return {"tools": capability.sync_tools(), "skills": capability.sync_skills()}


@router.get("/bindings")
def list_bindings(subject: str | None = None,
                  auth: tuple[Principal, str] = Depends(current)) -> dict:
    return {"items": capability.list_bindings(subject)}


@router.post("/bindings")
def create_binding(body: BindingIn, _: Principal = Depends(_need_write)) -> dict:
    if not body.subject.startswith(("user:", "role:")):
        raise HTTPException(400, "subject 必须以 user: 或 role: 开头")
    try:
        bid = capability.upsert_binding(body.subject, body.kind, body.target, body.allowed, body.note)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"id": bid}


@router.delete("/bindings/{binding_id}")
def delete_binding(binding_id: int, _: Principal = Depends(_need_write)) -> dict:
    try:
        capability.delete_binding(binding_id)
    except KeyError:
        raise HTTPException(404, "绑定不存在")
    return {"ok": True}
