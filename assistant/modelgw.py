"""模型接入层：OpenAI 兼容协议 + 计量。

设计要点：
- 只做「一层薄适配」，不引框架；换 provider 只改 ModelConfig
- 每次调用（成功或失败）都调一次 recorder，由调用方决定落哪张表
- tool_call 的 arguments 是模型给的 JSON 字符串，解析失败不崩，原文塞进 args["_raw"]
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from openai import OpenAI

from assistant.pricing import compute_cost


@dataclass
class ModelConfig:
    provider: str
    model: str
    base_url: str
    api_key: str | None = None
    cost_in: float = 0.0          # 元 / 1K，输入（缓存未命中）
    cost_out: float = 0.0         # 元 / 1K，输出
    max_tokens: int = 2048
    cost_cache_in: float = 0.0    # 元 / 1K，输入（缓存命中）
    peak_pricing: bool = False    # true = 上面存的是高峰价，空闲时段按半价
    fallback: "ModelConfig | None" = None

    def cost_of(self, cache_hit_tokens: int, cache_miss_tokens: int,
                completion_tokens: int) -> float:
        return compute_cost(cache_hit_tokens=cache_hit_tokens, cache_miss_tokens=cache_miss_tokens,
                            completion_tokens=completion_tokens, cost_in=self.cost_in,
                            cost_cache_in=self.cost_cache_in, cost_out=self.cost_out,
                            peak_pricing=self.peak_pricing)


@dataclass
class ChatResult:
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_hit_tokens: int = 0
    cache_miss_tokens: int = 0
    cost: float = 0.0
    latency_ms: int = 0
    # DeepSeek 思考模式下，带 tool_calls 的 assistant 消息必须把它原样回传，
    # 否则下一轮直接 400：The `reasoning_content` in the thinking mode must be passed back.
    reasoning_content: str = ""
    fallback_from: str = ""


def _normalize_tool_calls(raw_calls: Any) -> list[dict]:
    out: list[dict] = []
    for tc in raw_calls or []:
        fn = getattr(tc, "function", None)
        name = getattr(fn, "name", "") if fn else ""
        raw_args = getattr(fn, "arguments", "") if fn else ""
        try:
            args = json.loads(raw_args) if raw_args else {}
            if not isinstance(args, dict):
                args = {"_raw": raw_args}
        except (json.JSONDecodeError, TypeError):
            args = {"_raw": raw_args}
        out.append({"id": getattr(tc, "id", ""), "name": name, "args": args})
    return out


class ModelGateway:
    def __init__(self, cfg: ModelConfig, recorder: Callable[[dict], None] | None = None):
        self.cfg = cfg
        self.recorder = recorder
        self._client = OpenAI(
            base_url=cfg.base_url,
            api_key=cfg.api_key or "not-needed",
            timeout=60.0,
        )

    def _call_once(self, cfg: ModelConfig, client: OpenAI, messages: list[dict],
                   tools: list[dict] | None, temperature: float,
                   max_tokens_override: int | None,
                   fallback_from: str = "") -> ChatResult:
        eff_max_tokens = (
            max(cfg.max_tokens, int(max_tokens_override))
            if max_tokens_override
            else cfg.max_tokens
        )
        payload: dict[str, Any] = {
            "model": cfg.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": eff_max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        started = time.monotonic()
        try:
            resp = client.chat.completions.create(**payload)
        except Exception as exc:                     # noqa: BLE001
            self._record(
                cfg=cfg, status="error", error=str(exc),
                latency_ms=int((time.monotonic() - started) * 1000),
                fallback_from=fallback_from,
            )
            raise

        latency_ms = int((time.monotonic() - started) * 1000)
        msg = resp.choices[0].message
        usage = getattr(resp, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        hit = int(getattr(usage, "prompt_cache_hit_tokens", 0) or 0)
        miss = int(getattr(usage, "prompt_cache_miss_tokens", 0) or 0)
        if hit == 0 and miss == 0:
            miss = prompt_tokens
        elif hit + miss != prompt_tokens:
            miss = max(prompt_tokens - hit, 0)
        result = ChatResult(
            content=msg.content or "",
            tool_calls=_normalize_tool_calls(getattr(msg, "tool_calls", None)),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cache_hit_tokens=hit,
            cache_miss_tokens=miss,
            cost=cfg.cost_of(hit, miss, completion_tokens),
            latency_ms=latency_ms,
            reasoning_content=getattr(msg, "reasoning_content", "") or "",
            fallback_from=fallback_from,
        )
        self._record(cfg=cfg, status="ok", result=result, fallback_from=fallback_from)
        return result

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             temperature: float = 0.2,
             max_tokens_override: int | None = None) -> ChatResult:
        try:
            return self._call_once(self.cfg, self._client, messages, tools, temperature, max_tokens_override)
        except Exception as first_exc:               # noqa: BLE001
            if not self.cfg.fallback:
                raise
            # 配置了备选模型时：主模型先快速重试 1 次，仍失败则自动降级至备选模型并落审计
            time.sleep(0.35)
            try:
                return self._call_once(self.cfg, self._client, messages, tools, temperature, max_tokens_override)
            except Exception:                        # noqa: BLE001
                fb = self.cfg.fallback
                fb_client = OpenAI(base_url=fb.base_url, api_key=fb.api_key or "not-needed", timeout=60.0)
                return self._call_once(
                    fb, fb_client, messages, tools, temperature, max_tokens_override,
                    fallback_from=self.cfg.model,
                )

    def _record(self, *, cfg: ModelConfig | None = None, status: str, result: ChatResult | None = None,
                error: str | None = None, latency_ms: int = 0, fallback_from: str = "") -> None:
        if not self.recorder:
            return
        use_cfg = cfg or self.cfg
        record = {
            "provider": use_cfg.provider,
            "model": use_cfg.model,
            "prompt_tokens": result.prompt_tokens if result else 0,
            "completion_tokens": result.completion_tokens if result else 0,
            "cache_hit_tokens": result.cache_hit_tokens if result else 0,
            "cache_miss_tokens": result.cache_miss_tokens if result else 0,
            "cost": result.cost if result else 0.0,
            "latency_ms": result.latency_ms if result else latency_ms,
            "status": status,
            "error": error,
            "fallback_from": fallback_from or None,
        }
        try:
            self.recorder(record)
        except Exception:      # noqa: BLE001 - 记录失败不能影响主流程
            pass
