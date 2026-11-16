"""助手侧读平台配置（`platform_config` 表）。

与 RAG 的 remote_config 不同：小马只需要两个功能开关，所以只有 get_bool，
30 秒 TTL，任何异常都回落默认值 —— 配置中心挂了不能把小马也带停。

刻意直接读库、不走 HTTP：小马本来就连 `zebra_cicd`（会话/审批/工具统计都在那儿），
多一跳 HTTP 只是多一个失败点。
"""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger(__name__)

TTL = 30.0
_lock = threading.Lock()
_cache: dict[str, str] = {}
_fetched_at = 0.0


def _refresh() -> None:
    global _cache, _fetched_at
    try:
        from assistant.model_cli import _conn
        with _conn() as conn, conn.cursor() as cur:
            # 必须 COALESCE：没改过的项 value 是 NULL，只取 value 会拿到空串，
            # 布尔开关就会「一直是 false」——那种错看起来像功能坏了。
            cur.execute("SELECT key, COALESCE(value, default_value) FROM platform_config")
            _cache = {k: (v or "") for k, v in cur.fetchall()}
    except Exception as exc:                       # noqa: BLE001
        log.debug("读平台配置失败，继续用缓存/默认值：%s", exc)
    finally:
        _fetched_at = time.time()


def get_bool(key: str, default: bool) -> bool:
    with _lock:
        if time.time() - _fetched_at > TTL:
            _refresh()
        raw = _cache.get(key)
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def write_enabled(requested: bool) -> tuple[bool, str | None]:
    """是否允许这一轮执行写操作。

    用户在前端勾了「允许写」还要再过一道平台开关：关闭后是全平台生效（含 MCP 与管理脚本），
    不能只靠前端那个勾选框——它只是"这一次"的意愿，不是"这个平台"的策略。
    """
    if not requested:
        return False, None
    if not get_bool("feature.agent.write_enabled", True):
        return False, "管理员已在「平台设置 → 功能开关」关闭助手写操作（feature.agent.write_enabled=false）"
    return True, None
