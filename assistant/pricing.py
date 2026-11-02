"""峰谷时段与精确成本。

DeepSeek 的计费维度（2026-11 官方价，单位元/百万 tokens）：
- 输入 · 缓存命中：空闲 0.02，高峰 0.04
- 输入 · 缓存未命中：空闲 1.00，高峰 2.00
- 输出：空闲 4.00，高峰 8.00
高峰 = 北京时间周一至周五 09:00-12:00、14:00-18:00（不含法定节假日）。

已知不精确的地方：**中国法定节假日**没有内置日历，节假日会被当成高峰（成本略高估）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
PEAK_WINDOWS = ((9, 12), (14, 18))


def is_peak(now: datetime | None = None) -> bool:
    now = now or datetime.now(CST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=CST)
    local = now.astimezone(CST)
    if local.weekday() >= 5:                 # 周六日全天空闲
        return False
    hour = local.hour
    return any(start <= hour < end for start, end in PEAK_WINDOWS)


def effective_prices(cost_in: float, cost_cache_in: float, cost_out: float,
                     peak_pricing: bool, now: datetime | None = None) -> tuple[float, float, float]:
    """返回当下生效的 (未命中输入价, 命中输入价, 输出价)，单位元/1K tokens。

    peak_pricing=True 表示库里存的是高峰价，空闲时段按官方规则打对折。
    """
    if not peak_pricing or is_peak(now):
        return cost_in, cost_cache_in, cost_out
    return cost_in / 2, cost_cache_in / 2, cost_out / 2


def compute_cost(*, cache_hit_tokens: int, cache_miss_tokens: int, completion_tokens: int,
                 cost_in: float, cost_cache_in: float, cost_out: float,
                 peak_pricing: bool = False, now: datetime | None = None) -> float:
    miss_price, hit_price, out_price = effective_prices(cost_in, cost_cache_in, cost_out,
                                                        peak_pricing, now)
    total = (cache_hit_tokens * hit_price
             + cache_miss_tokens * miss_price
             + completion_tokens * out_price) / 1000
    return round(total, 6)
