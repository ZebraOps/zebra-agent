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


@dataclass
class ModelConfig:
    provider: str
    model: str
    base_url: str
    api_key: str | None = None
    cost_in: float = 0.0          # 元 / 1K prompt tokens
    cost_out: float = 0.0         # 元 / 1K completion tokens
    max_tokens: int = 2048

    def cost_of(self, prompt_tokens: int, completion_tokens: int) -> float:
        return round((prompt_tokens * self.cost_in + completion_tokens * self.cost_out) / 1000, 6)


@dataclass
class ChatResult:
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost: float = 0.0
    latency_ms: int = 0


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

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             temperature: float = 0.2) -> ChatResult:
        payload: dict[str, Any] = {
            "model": self.cfg.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": self.cfg.max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        started = time.monotonic()
        try:
            resp = self._client.chat.completions.create(**payload)
        except Exception as exc:                     # noqa: BLE001 - 要原样交给上层
            self._record(status="error", error=str(exc), latency_ms=int((time.monotonic() - started) * 1000))
            raise

        latency_ms = int((time.monotonic() - started) * 1000)
        msg = resp.choices[0].message
        usage = getattr(resp, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        result = ChatResult(
            content=msg.content or "",
            tool_calls=_normalize_tool_calls(getattr(msg, "tool_calls", None)),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost=self.cfg.cost_of(prompt_tokens, completion_tokens),
            latency_ms=latency_ms,
        )
        self._record(status="ok", result=result)
        return result

    def _record(self, *, status: str, result: ChatResult | None = None,
                error: str | None = None, latency_ms: int = 0) -> None:
        if not self.recorder:
            return
        record = {
            "provider": self.cfg.provider,
            "model": self.cfg.model,
            "prompt_tokens": result.prompt_tokens if result else 0,
            "completion_tokens": result.completion_tokens if result else 0,
            "cost": result.cost if result else 0.0,
            "latency_ms": result.latency_ms if result else latency_ms,
            "status": status,
            "error": error,
        }
        try:
            self.recorder(record)
        except Exception:      # noqa: BLE001 - 记录失败不能影响主流程
            pass
