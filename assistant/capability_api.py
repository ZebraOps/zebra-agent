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


class ToolEdit(BaseModel):
    title_zh: str | None = None
    descr_zh: str | None = None
    service: str | None = None
    method: str | None = None
    path: str | None = None
    perm: str | None = None
    risk: str | None = None


class NewTool(BaseModel):
    name: str
    service: str
    method: str = "GET"
    path: str
    perm: str = ""
    risk: str = "read"
    title_zh: str = ""
    descr_zh: str = ""


class NewSkill(BaseModel):
    name: str
    desc: str
    body: str = ""
    version: str = "1.0.0"


class SkillPatch(BaseModel):
    body: str | None = None
    desc: str | None = None
    version: str | None = None
    enabled: bool | None = None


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


@router.post("/tools")
def create_tool(body: NewTool, _: Principal = Depends(_need_write)) -> dict:
    """手工登记一个工具：直接映射到网关接口。risk 只能 read/write。"""
    try:
        capability.add_manual_tool(name=body.name, service=body.service, method=body.method,
                                   gw_path=body.path, perm=body.perm, risk=body.risk,
                                   title_zh=body.title_zh, descr_zh=body.descr_zh)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True}


@router.put("/tools/{name}")
def update_tool(name: str, body: ToolEdit, _: Principal = Depends(_need_write)) -> dict:
    """改工具。中文名/说明对所有工具生效；连接信息只有手工工具能改。"""
    try:
        capability.update_tool(name, title_zh=body.title_zh, descr_zh=body.descr_zh,
                               service=body.service, method=body.method, gw_path=body.path,
                               perm=body.perm, risk=body.risk)
    except KeyError:
        raise HTTPException(404, f"工具不存在：{name}")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True}


@router.post("/skills")
def create_skill(body: NewSkill, _: Principal = Depends(_need_write)) -> dict:
    try:
        path = capability.create_skill(name=body.name, desc=body.desc, body=body.body,
                                       version=body.version)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "path": str(path)}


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


@router.get("/skills/{name}")
def get_skill(name: str, auth: tuple[Principal, str] = Depends(current)) -> dict:
    row = capability.get_skill(name)
    if not row:
        raise HTTPException(404, f"skill 不存在：{name}")
    return row


@router.patch("/skills/{name}")
def patch_skill(name: str, body: SkillPatch, _: Principal = Depends(_need_write)) -> dict:
    """改正文/描述/版本，或启停。"""
    try:
        if body.enabled is not None:
            capability.set_skill_enabled(name, body.enabled)
        capability.update_skill(name, body=body.body, desc=body.desc, version=body.version)
    except KeyError:
        raise HTTPException(404, f"skill 不存在：{name}")
    return {"ok": True}


@router.get("/skills/{name}/history")
def skill_history(name: str, auth: tuple[Principal, str] = Depends(current)) -> dict:
    return {"items": capability.list_skill_history(name)}


@router.get("/skills/{name}/history/{history_id}")
def skill_history_detail(name: str, history_id: int,
                         auth: tuple[Principal, str] = Depends(current)) -> dict:
    snap = capability.get_skill_history(history_id)
    if not snap or snap["name"] != name:
        raise HTTPException(404, "历史版本不存在")
    return snap


@router.post("/skills/{name}/history/{history_id}/rollback")
def skill_rollback(name: str, history_id: int,
                   principal: Principal = Depends(_need_write)) -> dict:
    try:
        capability.rollback_skill(name, history_id, saved_by=principal.name or principal.sub)
    except KeyError:
        raise HTTPException(404, "历史版本不存在")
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


@router.get("/blast-radius")
def get_blast_radius(subject_kind: str = "user",
                     subject: str = "1",
                     auth: tuple[Principal, str] = Depends(current)) -> dict:
    """四层权限与 AI 爆炸半径透视矩阵（与 RBAC / 网关 / 能力绑定同源计算）。"""
    from assistant.blast_radius import simulate_blast_radius
    return simulate_blast_radius(subject_kind, subject)
