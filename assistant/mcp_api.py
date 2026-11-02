"""MCP 服务器管理接口：/assistant/mcp"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from assistant import mcp_admin
from assistant.deps import Principal, current
from assistant.model_api import _need_write

router = APIRouter(prefix="/assistant/mcp", tags=["mcp"])


class ServerIn(BaseModel):
    name: str
    transport: str = "stdio"
    desc: str = ""
    command: str = ""
    args: list[str] = []
    url: str = ""
    env: dict = {}


class ToggleIn(BaseModel):
    enabled: bool | None = None
    read_only: bool | None = None


@router.get("/servers")
def list_servers(auth: tuple[Principal, str] = Depends(current)) -> dict:
    return {"items": mcp_admin.list_servers()}


@router.post("/servers")
def add_server(body: ServerIn, _: Principal = Depends(_need_write)) -> dict:
    try:
        sid = mcp_admin.add_server(name=body.name, transport=body.transport, desc=body.desc,
                                   command=body.command, args=body.args, url=body.url,
                                   env=body.env)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"id": sid}


@router.patch("/servers/{server_id}")
def toggle(server_id: int, body: ToggleIn, _: Principal = Depends(_need_write)) -> dict:
    try:
        if body.enabled is not None:
            mcp_admin.set_enabled(server_id, body.enabled)
        if body.read_only is not None:
            mcp_admin.set_read_only(server_id, body.read_only)
    except KeyError:
        raise HTTPException(404, "服务器不存在")
    return {"ok": True}


@router.delete("/servers/{server_id}")
def remove(server_id: int, _: Principal = Depends(_need_write)) -> dict:
    try:
        mcp_admin.delete_server(server_id)
    except KeyError:
        raise HTTPException(404, "服务器不存在")
    return {"ok": True}


@router.post("/servers/{server_id}/probe")
def probe(server_id: int, _: Principal = Depends(_need_write)) -> dict:
    try:
        return mcp_admin.probe(server_id)
    except KeyError:
        raise HTTPException(404, "服务器不存在")
