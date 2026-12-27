"""模型配置接口：让大人在页面上填 provider / base_url / key，然后真调一次验证。

安全约定：
- key 只写不读：GET 一律返回掩码，永不回显明文
- 所有写操作要 agent:model:write（admin 天然有；agent-mcp 没有）
- 测试连接失败时返回上游错误摘要，但不回传 key
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from agent_api.auth import Principal
from assistant import crypto, model_cli
from assistant.deps import current
from assistant.modelgw import ModelConfig, ModelGateway

router = APIRouter(prefix="/assistant/models", tags=["models"])


class ModelIn(BaseModel):
    provider: str
    model: str
    base_url: str
    api_key: str | None = None
    cost_in: float = 0.0
    cost_out: float = 0.0
    max_tokens: int = 2048
    cost_cache_in: float = 0.0
    peak_pricing: bool = False
    fallback_model_id: int | None = None


class ModelPatch(BaseModel):
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    cost_in: float | None = None
    cost_out: float | None = None
    max_tokens: int | None = None
    enabled: bool | None = None
    cost_cache_in: float | None = None
    peak_pricing: bool | None = None
    # 传 0 表示清空备选降级模型
    fallback_model_id: int | None = None


def _need_write(auth: tuple[Principal, str] = Depends(current)) -> Principal:
    principal = auth[0]
    if not principal.has("agent:model:write"):
        raise HTTPException(403, "缺少权限点 agent:model:write")
    return principal


@router.get("/billing")
def get_billing(auth: tuple[Principal, str] = Depends(current)) -> dict:
    """全渠道（小马 SSE + 知识库 RAG 同步/流式）统一账单、预算水位与降级统计。"""
    from assistant.billing import billing_summary
    return billing_summary(trigger_alert_if_exceeded=True)


@router.get("")
def list_models(auth: tuple[Principal, str] = Depends(current)) -> dict:
    return {"items": model_cli.list_models()}


@router.post("")
def create_model(body: ModelIn, _: Principal = Depends(_need_write)) -> dict:
    if not body.base_url.startswith(("http://", "https://")):
        raise HTTPException(400, "base_url 必须以 http:// 或 https:// 开头")
    mid = model_cli.add(body.provider, body.model, body.base_url, body.api_key,
                        body.cost_in, body.cost_out, body.max_tokens,
                        body.cost_cache_in, body.peak_pricing,
                        fallback_model_id=body.fallback_model_id or None)
    return {"id": mid}


@router.patch("/{model_id}")
def update_model(model_id: int, body: ModelPatch, _: Principal = Depends(_need_write)) -> dict:
    from assistant.billing import ensure_billing_schema
    ensure_billing_schema()
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    if "fallback_model_id" in patch:
        if patch["fallback_model_id"] == model_id:
            raise HTTPException(400, "备选降级模型不能指向自身")
        if patch["fallback_model_id"] == 0:
            patch["fallback_model_id"] = None
    if "api_key" in patch:
        patch["key_cipher"] = crypto.encrypt(patch.pop("api_key"))
    if not patch:
        raise HTTPException(400, "没有要修改的字段")
    sets = ", ".join(f"{k} = %s" for k in patch)
    with model_cli._conn() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE agent_model SET {sets} WHERE id = %s",
                    (*patch.values(), model_id))
        if cur.rowcount == 0:
            raise HTTPException(404, "模型不存在")
    return {"ok": True}


@router.post("/{model_id}/default")
def set_default(model_id: int, _: Principal = Depends(_need_write)) -> dict:
    model_cli.set_default(model_id)
    return {"ok": True}


@router.delete("/{model_id}")
def delete_model(model_id: int, _: Principal = Depends(_need_write)) -> dict:
    with model_cli._conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM agent_model WHERE id = %s AND is_default = false", (model_id,))
        if cur.rowcount == 0:
            raise HTTPException(400, "删除失败：模型不存在，或它是当前默认模型（先换默认再删）")
    return {"ok": True}


@router.post("/{model_id}/test")
def test_model(model_id: int, _: Principal = Depends(_need_write)) -> dict:
    """真调一次模型。成功返回延迟与 token；失败返回上游错误摘要（不含 key）。"""
    cfg = model_cli.config_for(model_id)
    gw = ModelGateway(ModelConfig(cfg.provider, cfg.model, cfg.base_url, cfg.api_key,
                                  cfg.cost_in, cfg.cost_out, min(cfg.max_tokens, 64)))
    started = time.monotonic()
    try:
        result = gw.chat([{"role": "user", "content": "只回答两个字：收到"}], temperature=0)
    except Exception as exc:                             # noqa: BLE001
        msg = str(exc)
        for secret in filter(None, [cfg.api_key]):
            msg = msg.replace(secret, "***")
        return {"ok": False, "error": msg[:300],
                "latency_ms": int((time.monotonic() - started) * 1000)}
    return {"ok": True, "sample": (result.content or "")[:80],
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "latency_ms": result.latency_ms}
