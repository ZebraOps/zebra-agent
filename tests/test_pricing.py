"""精确计费：峰谷判定 + 缓存命中/未命中分别计价。"""
from datetime import datetime, timedelta, timezone

from assistant.modelgw import ModelConfig, ModelGateway
from assistant.pricing import compute_cost, effective_prices, is_peak

CST = timezone(timedelta(hours=8))


def _dt(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=CST)


def test_peak_windows():
    assert is_peak(_dt(2026, 11, 2, 9, 30)) is True       # 周一上午
    assert is_peak(_dt(2026, 11, 2, 11, 59)) is True
    assert is_peak(_dt(2026, 11, 2, 12, 0)) is False      # 午休
    assert is_peak(_dt(2026, 11, 2, 13, 59)) is False
    assert is_peak(_dt(2026, 11, 2, 14, 0)) is True       # 下午高峰
    assert is_peak(_dt(2026, 11, 2, 18, 0)) is False      # 18 点后空闲
    assert is_peak(_dt(2026, 11, 2, 22, 0)) is False
    assert is_peak(_dt(2026, 11, 7, 10, 0)) is False      # 周六全天空闲


def test_idle_is_half_price():
    miss, hit, out = effective_prices(0.002, 0.00004, 0.008, peak_pricing=True,
                                      now=_dt(2026, 11, 2, 20, 0))
    assert (miss, hit, out) == (0.001, 0.00002, 0.004)


def test_peak_keeps_listed_price():
    miss, hit, out = effective_prices(0.002, 0.00004, 0.008, peak_pricing=True,
                                      now=_dt(2026, 11, 2, 10, 0))
    assert (miss, hit, out) == (0.002, 0.00004, 0.008)


def test_cost_uses_cache_hit_price():
    # 1000 命中 + 1000 未命中 + 500 输出，高峰价
    cost = compute_cost(cache_hit_tokens=1000, cache_miss_tokens=1000, completion_tokens=500,
                        cost_in=0.002, cost_cache_in=0.00004, cost_out=0.008,
                        peak_pricing=True, now=_dt(2026, 11, 2, 10, 0))
    expected = (1000 * 0.00004 + 1000 * 0.002 + 500 * 0.008) / 1000
    assert round(cost, 6) == round(expected, 6) == 0.00604


def test_cost_matches_documented_example():
    """官方口径：deepseek-flash 高峰 输入2元/百万、输出8元/百万。
    1M 未命中输入 + 0.5M 输出 = 2 + 4 = 6 元。"""
    cost = compute_cost(cache_hit_tokens=0, cache_miss_tokens=1_000_000, completion_tokens=500_000,
                        cost_in=0.002, cost_cache_in=0.00004, cost_out=0.008,
                        peak_pricing=True, now=_dt(2026, 11, 2, 10, 0))
    assert cost == 6.0


def test_gateway_reads_cache_fields(monkeypatch):
    import types

    class Usage:
        prompt_tokens = 1000
        completion_tokens = 200
        prompt_cache_hit_tokens = 800
        prompt_cache_miss_tokens = 200

    class Client:
        def __init__(self, **kw):
            class C:
                def create(self, **kw2):
                    msg = types.SimpleNamespace(content="ok", tool_calls=None)
                    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=Usage())
            self.chat = types.SimpleNamespace(completions=C())

    monkeypatch.setattr("assistant.modelgw.OpenAI", Client)
    cfg = ModelConfig("deepseek", "m", "https://x/v1", "k", 0.002, 0.008, 512,
                      cost_cache_in=0.00004, peak_pricing=False)
    r = ModelGateway(cfg).chat([{"role": "user", "content": "x"}])
    assert (r.cache_hit_tokens, r.cache_miss_tokens) == (800, 200)
    # peak_pricing=False → 用存的价格直算（这里当作一直生效）
    assert round(r.cost, 6) == round((800 * 0.00004 + 200 * 0.002 + 200 * 0.008) / 1000, 6)


def test_gateway_without_cache_fields_counts_all_as_miss(monkeypatch):
    import types

    class Usage:
        prompt_tokens = 120
        completion_tokens = 30

    class Client:
        def __init__(self, **kw):
            class C:
                def create(self, **kw2):
                    msg = types.SimpleNamespace(content="ok", tool_calls=None)
                    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=Usage())
            self.chat = types.SimpleNamespace(completions=C())

    monkeypatch.setattr("assistant.modelgw.OpenAI", Client)
    cfg = ModelConfig("p", "m", "https://x/v1", "k", 0.001, 0.002, 512)
    r = ModelGateway(cfg).chat([{"role": "user", "content": "x"}])
    assert r.cache_miss_tokens == 120 and r.cache_hit_tokens == 0
    assert round(r.cost, 6) == round((120 * 0.001 + 30 * 0.002) / 1000, 6)
