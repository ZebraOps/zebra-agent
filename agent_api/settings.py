"""平台全局配置中心（P1）。

为什么要它：改一个阈值要动 config.py 或 stack.env 再重启服务，等于只有开发者能改、
且没有留痕。这里把「模型通道 / 检索参数 / 入库限额 / 功能开关」收进一张表，
页面改完 30 秒内热生效。

两条硬约束：
1. **敏感值只写不读**：面向前端的接口永远只回掩码，明文只走内网 /internal 端点（要 token）。
2. **写入即校验**：类型不对当场拒（`min_score="abc"` 存进去要等运行时才炸，那种错最难查）。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import psycopg2
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from .auth import Principal, require

ROOT = Path(__file__).resolve().parents[1]
GROUP_ORDER = ["模型与向量", "检索与答案", "入库与切片", "发布策略", "权限与会话", "功能开关", "通知"]

# 分组内的展示顺序：常用的排前面。按 key 字母序排会把「最大回答长度」排在「相似度阈值」前面，
# 用户找阈值要往下翻 —— 顺序也是信息。
KEY_ORDER = [
    "feature.agent.daily_budget_yuan", "feature.agent.monthly_budget_yuan",
    "rag.min_score", "rag.top_k", "rag.llm.temperature", "rag.llm.max_tokens",
    "rag.llm.model", "rag.llm.endpoint", "rag.llm.api_key",
    "rag.embedding.model", "rag.embedding.api_base", "rag.embedding.dim",
    "rag.rerank.model", "rag.rerank.enabled",
    "rag.version_keep", "rag.rate_limit.query_per_min", "rag.rate_limit.ingest_per_hour",
    "rag.chunk_size", "rag.chunk_overlap", "rag.upload.max_mb", "rag.upload.max_zip_entries",
    "cicd.deploy.watch_window_minutes", "cicd.deploy.watch_auto_approval",
    "cicd.deploy.max_batch_size", "cicd.task.stale_timeout_minutes",
    "rbac.password.min_length", "rbac.access_token_expire_minutes",
]
MASK_PREFIX = "••••"


# ---------------- 连接 ----------------
def _dsn() -> str:
    """与 assistant/model_cli._dsn 同一套取值顺序，但库固定为 zebra_cicd。

    PG_SERVER 是 `host:port` 形式（start-all 从 stack.env 注入），端口从里面拆。
    只读 deploy/.env 会回落 5432 —— PG 已经迁到 15432，那是「连不上」的经典假象。
    """
    if os.environ.get("ZEBRA_SETTINGS_DSN"):
        return os.environ["ZEBRA_SETTINGS_DSN"]
    user = os.environ.get("PG_USER", "zebra")
    pw = os.environ.get("PG_PASSWORD", "")
    host = os.environ.get("PG_SERVER") or os.environ.get("PG_HOST") or "127.0.0.1"
    port = os.environ.get("PG_PORT") or ""
    if ":" in host:
        host, _, embedded = host.rpartition(":")
        port = port or embedded
    port = port or "5432"
    return f"postgresql://{user}:{pw}@{host}:{port}/zebra_cicd"


def _conn():
    return psycopg2.connect(_dsn(), connect_timeout=5)


# ---------------- 类型与掩码 ----------------
def _coerce(value: str, vtype: str) -> Any:
    """把 text 转成真实类型；转不了就抛 ValueError（由调用方转成 422）。"""
    v = (value or "").strip()
    if vtype == "int":
        if not v:
            raise ValueError("不能为空")
        return int(v)
    if vtype == "float":
        if not v:
            raise ValueError("不能为空")
        f = float(v)
        return f
    if vtype == "bool":
        return v.lower() in ("1", "true", "yes", "on")
    return value


def _mask(value: str | None) -> str | None:
    if not value:
        return None
    return MASK_PREFIX + value[-4:] if len(value) > 4 else MASK_PREFIX


def _row_out(row: dict) -> dict:
    """行 → 前端展示结构。敏感项只给掩码 + has_value。"""
    eff = row["value"] if row["value"] is not None else row["default_value"]
    out = {
        "key": row["key"],
        "group": row["group_key"],
        "label": row["label"],
        "type": row["value_type"],
        "secret": row["secret"],
        "description": row["description"],
        "choices": row["choices"],
        "default_value": None if row["secret"] else row["default_value"],
        "source": "平台配置" if row["value"] is not None else "默认值",
        # 改了要重启才生效的项：页面必须明说，否则用户以为「保存成功=已生效」
        "restart_required": bool(row.get("restart_required")),
        "updated_by": row["updated_by"],
        "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
    }
    if row["secret"]:
        out["value"] = None
        out["masked_value"] = _mask(eff)
        out["has_value"] = bool(eff)
    else:
        out["value"] = eff
    return out


# ---------------- 读写 ----------------
def list_items(group: str | None = None) -> dict:
    with _conn() as c, c.cursor() as cur:
        cur.execute("""
            SELECT key, group_key, label, value, default_value, value_type,
                   choices, secret, description, updated_by, updated_at, restart_required
            FROM platform_config
            ORDER BY array_position(%s::text[], group_key), key
        """, (GROUP_ORDER,))
        rows = [_dict(cur, r) for r in cur.fetchall()]
        rank = {k: i for i, k in enumerate(KEY_ORDER)}
        rows.sort(key=lambda r: (GROUP_ORDER.index(r["group_key"]) if r["group_key"] in GROUP_ORDER else 99,
                                 rank.get(r["key"], 999), r["key"]))
        cur.execute("SELECT version FROM platform_config_state WHERE id=1")
        version = cur.fetchone()[0]
    if group:
        rows = [r for r in rows if r["group_key"] == group]
    # 未知分组不能再被静默丢掉：只按固定顺序过滤时，新加的分组（例如「通知」）
    # 库里明明有行、页面上却整组消失，用户以为配置没生效。固定的排前面，其余按出现顺序追加。
    seen = []
    for r in rows:
        g = r["group_key"]
        if g in GROUP_ORDER or g in seen:
            continue
        seen.append(g)
    groups = [g for g in GROUP_ORDER if any(r["group_key"] == g for r in rows)] + seen
    return {
        "version": version,
        "groups": [{"name": g, "items": [_row_out(r) for r in rows if r["group_key"] == g]} for g in groups],
    }


def _dict(cur, row) -> dict:
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def effective(service: str | None = None) -> dict:
    """服务侧取值：含敏感明文。只允许内网 + token。"""
    with _conn() as c, c.cursor() as cur:
        cur.execute("SELECT key, value, default_value, value_type, secret FROM platform_config")
        rows = cur.fetchall()
        cur.execute("SELECT version FROM platform_config_state WHERE id=1")
        version = cur.fetchone()[0]
    values, typed = {}, {}
    for key, value, default, vtype, secret in rows:
        raw = value if value is not None else default
        if raw is None:
            continue
        values[key] = raw
        if not secret:
            try:
                typed[key] = _coerce(raw, vtype)
            except ValueError:
                typed[key] = raw
    return {"version": version, "service": service, "values": values, "typed": typed}


class Item(BaseModel):
    key: str
    value: str | None = Field(default=None, description="secret 项传 null 表示不修改")


class UpdateBody(BaseModel):
    items: list[Item]


def update_items(items: list[Item], actor: str) -> dict:
    if not items:
        return {"updated": 0, "version": None}
    changed, errors = [], []
    with _conn() as c, c.cursor() as cur:
        for it in items:
            cur.execute(
                "SELECT value_type, secret, choices, value FROM platform_config WHERE key=%s", (it.key,)
            )
            row = cur.fetchone()
            if not row:
                errors.append(f"{it.key}：不存在的配置项")
                continue
            vtype, secret, choices, old_value = row
            if it.value is None:
                # secret 项留空 = 保持原值；非 secret 项留空 = 恢复默认
                if secret:
                    continue
                new_value = None
            else:
                raw = it.value.strip()
                if raw == "" and secret:
                    continue
                try:
                    _coerce(raw, vtype)
                except ValueError as exc:
                    errors.append(f"{it.key}：{vtype} 类型不合法（{exc}）")
                    continue
                if choices and raw not in [str(x) for x in choices]:
                    errors.append(f"{it.key}：只能是 {choices} 之一")
                    continue
                new_value = raw
            if new_value == old_value:
                continue                      # 值没变，不写库、不记审计
            cur.execute(
                "UPDATE platform_config SET value=%s, updated_by=%s, updated_at=now() WHERE key=%s",
                (new_value, actor, it.key),
            )
            changed.append(it.key)
            cur.execute(
                "INSERT INTO platform_config_audit (key, old_value, new_value, masked, actor) "
                "VALUES (%s, %s, %s, %s, %s)",
                (it.key, None if secret else old_value, None if secret else new_value, secret, actor),
            )
        if changed:
            cur.execute("UPDATE platform_config_state SET version=version+1, updated_at=now() WHERE id=1")
        # 无论有没有变更都要单独 SELECT：UPDATE 不返回结果集，fetchone 会 ProgrammingError
        cur.execute("SELECT version FROM platform_config_state WHERE id=1")
        version = cur.fetchone()[0]
        c.commit()
    if errors:
        # 部分成功也要说清楚：不然用户以为全改了
        raise HTTPException(422, "；".join(errors))
    return {"updated": len(changed), "keys": changed, "version": version}


def reset_key(key: str, actor: str) -> dict:
    with _conn() as c, c.cursor() as cur:
        cur.execute("SELECT secret, value FROM platform_config WHERE key=%s", (key,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, f"不存在的配置项：{key}")
        secret, old = row
        if old is None:
            cur.execute("SELECT version FROM platform_config_state WHERE id=1")
            version = cur.fetchone()[0]
            c.commit()
            return {"key": key, "version": version, "unchanged": True}
        cur.execute(
            "UPDATE platform_config SET value=NULL, updated_by=%s, updated_at=now() WHERE key=%s",
            (actor, key),
        )
        cur.execute(
            "INSERT INTO platform_config_audit (key, old_value, new_value, masked, actor) "
            "VALUES (%s, %s, NULL, %s, %s)",
            (key, None if secret else old, secret, actor),
        )
        cur.execute("UPDATE platform_config_state SET version=version+1, updated_at=now() WHERE id=1")
        cur.execute("SELECT version FROM platform_config_state WHERE id=1")
        version = cur.fetchone()[0]
        c.commit()
    return {"key": key, "version": version}


def audit(key: str | None = None, limit: int = 50) -> list[dict]:
    sql = ("SELECT id, key, old_value, new_value, masked, actor, created_at "
           "FROM platform_config_audit ")
    params: list[Any] = []
    if key:
        sql += "WHERE key=%s "
        params.append(key)
    sql += "ORDER BY id DESC LIMIT %s"
    params.append(limit)
    with _conn() as c, c.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    return [
        {"id": r[0], "key": r[1], "old_value": r[2], "new_value": r[3],
         "masked": r[4], "actor": r[5], "created_at": r[6].isoformat()}
        for r in rows
    ]


# ---------------- 路由 ----------------
def _actor(p: Principal) -> str:
    """审计里记的是人：Principal.name 是 RBAC 的 userName，没有就退到 sub（用户 id）。"""
    return getattr(p, "name", None) or str(getattr(p, "sub", "") or "page")


internal_router = APIRouter()


@internal_router.get("/settings/effective")
def internal_effective(service: str | None = None, x_internal_token: str | None = Header(default=None)):
    """服务侧拉配置。没配 token 就 503 —— 不能因为没配令牌变成「谁都能读密钥」。"""
    want = os.environ.get("ZEBRA_INTERNAL_TOKEN")
    if not want:
        raise HTTPException(503, "未配置 ZEBRA_INTERNAL_TOKEN，内部配置端点已关闭")
    if not x_internal_token or x_internal_token != want:
        raise HTTPException(403, "内部令牌无效")
    return effective(service)


router = APIRouter()


# 统一信封：前端 axios 拦截器只把 body.code == 200 当成功，裸 JSON 会被判成错误
# （页面表现是「读不到平台配置」，而接口明明 200 —— 这个坑在发布中心已经踩过一次）
def _ok(data):
    return {"code": 200, "message": "success", "data": data}


@router.get("/settings")
def get_settings(group: str | None = None, _: Principal = Depends(require("settings:read"))):
    try:
        return _ok(list_items(group))
    except psycopg2.Error as exc:
        raise HTTPException(503, f"配置库不可用：{exc.__class__.__name__}")


@router.put("/settings")
def put_settings(body: UpdateBody, p: Principal = Depends(require("settings:write"))):
    return _ok(update_items(body.items, _actor(p)))


@router.post("/settings/{key}/reset")
def post_reset(key: str, p: Principal = Depends(require("settings:write"))):
    return _ok(reset_key(key, _actor(p)))


@router.get("/settings/audit")
def get_audit(key: str | None = None, limit: int = 50, _: Principal = Depends(require("settings:read"))):
    return _ok({"items": audit(key, min(limit, 200))})
