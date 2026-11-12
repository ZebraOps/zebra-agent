"""Function calling 的执行侧：定义校验、参数校验、退避重试、熔断、错误分类。

设计来自菜鸟教程《工具调用（Function Calling）》一节的 ToolExecutor 框架，
做了三处补强（都在原设计里会静默出错的地方）：
  1. bool 是 int 的子类，类型校验先判 bool；
  2. "integer" 不接受 float，"number" 两者都收；
  3. 多余参数默认丢弃并记入 warnings，而不是直接失败（前向兼容）。

纯标准库，可直接拷进工程。自检：python3 tool_executor.py --selftest
"""
from __future__ import annotations

import random
import time

REQUIRED_TOP_FIELDS = ("name", "description", "parameters")


def validate_tool_definition(tool_def: dict) -> tuple[bool, str]:
    """定义完整性：三件套齐全，parameters 是带 properties 的 object。"""
    for field in REQUIRED_TOP_FIELDS:
        if field not in tool_def:
            return False, f"缺少必要字段: {field}"
    params = tool_def["parameters"]
    if not isinstance(params, dict) or "properties" not in params:
        return False, "参数定义缺少 properties 字段"
    for name in params.get("required", []):
        if name not in params["properties"]:
            return False, f"required 里的 {name} 没有对应定义"
    return True, "工具定义完整"


def _type_ok(value, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        # bool 先排除：isinstance(True, int) 为真
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True  # 未知类型不拦，交给下游


def validate_parameters(params: dict, tool_def: dict) -> tuple[bool, list[str], dict]:
    """一次收集全部错误。返回 (是否通过, 错误列表, 清洗后的参数)。"""
    errors: list[str] = []
    props = tool_def["parameters"]["properties"]
    required = tool_def["parameters"].get("required", [])

    for name in required:
        if name not in params or params[name] is None:
            errors.append(f"缺少必填参数: {name}")

    cleaned = dict(params)
    for name, value in list(params.items()):
        if name not in props:
            cleaned.pop(name, None)
            continue
        spec = props[name]
        expected = spec.get("type")
        if expected and not _type_ok(value, expected):
            errors.append(f"参数'{name}'应为{expected}类型，实际为{type(value).__name__}")
            continue
        if "minimum" in spec and isinstance(value, (int, float)) and value < spec["minimum"]:
            errors.append(f"参数'{name}'不能小于{spec['minimum']}")
        if "maximum" in spec and isinstance(value, (int, float)) and value > spec["maximum"]:
            errors.append(f"参数'{name}'不能大于{spec['maximum']}")
        if "enum" in spec and value not in spec["enum"]:
            errors.append(f"参数'{name}'必须是{spec['enum']}中的一个")

    # 可选参数补默认值
    for name, spec in props.items():
        if name not in cleaned and "default" in spec:
            cleaned[name] = spec["default"]

    return (len(errors) == 0, errors, cleaned)


class ExponentialBackoffRetry:
    """指数退避 + 抖动；只重试可重试错误。"""

    # 中英文都列：SDK/网关会把错误消息本地化，“API连接超时”里一个 timeout 都没有
    RETRYABLE = ("timeout", "timed out", "connection", "busy", "temporarily", "rate limit",
                 "超时", "连接失败", "网络", "繁忙", "限流")

    def __init__(self, max_retries: int = 3, base_delay: float = 1.0, max_delay: float = 30.0):
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay

    def is_retryable(self, error: BaseException) -> bool:
        text = str(error).lower()
        return any(word in text for word in self.RETRYABLE)

    def retry(self, func, *args, **kwargs):
        last_error: BaseException | None = None
        for attempt in range(self.max_retries):
            try:
                return func(*args, **kwargs)
            except Exception as exc:              # noqa: BLE001 - 由 is_retryable 分流
                last_error = exc
                if not self.is_retryable(exc) or attempt == self.max_retries - 1:
                    raise
                delay = min(self.base_delay * (2 ** attempt) + random.uniform(0, 1), self.max_delay)
                time.sleep(delay)
        if last_error:
            raise last_error


class CircuitBreaker:
    """三态熔断：连续失败到阈值即 open，超时后 half-open 试探。按工具维度各自一个实例。"""

    def __init__(self, failure_threshold: int = 5, reset_timeout: float = 60.0):
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self.failure_count = 0
        self.last_failure_time: float | None = None
        self.state = "closed"

    def _may_retry(self) -> bool:
        if self.last_failure_time is None:
            return True
        return time.time() - self.last_failure_time > self.reset_timeout

    def execute(self, func, *args, **kwargs):
        if self.state == "open":
            if not self._may_retry():
                raise RuntimeError("熔断器开启，服务暂时不可用")
            self.state = "half-open"
        try:
            result = func(*args, **kwargs)
        except Exception:
            self.failure_count += 1
            self.last_failure_time = time.time()
            if self.failure_count >= self.failure_threshold:
                self.state = "open"
            raise
        if self.state == "half-open":
            self.state = "closed"
            self.failure_count = 0
        return result


class ErrorHandler:
    """把异常翻成「模型能决策、用户能读懂」的结构。"""

    USER_TEXT = {
        "network": "网络连接失败，请检查网络后重试",
        "parameter": "输入参数不正确，请检查后重试",
        "authentication": "API 密钥无效，请检查配置",
        "resource": "调用频率过高或服务不可用，请稍后再试",
        "unknown": "系统繁忙，请稍后重试",
    }

    def classify(self, error: BaseException) -> str:
        text = str(error).lower()
        if any(w in text for w in ("timeout", "timed out", "connection", "network",
                                   "超时", "连接", "网络")):
            return "network"
        if any(w in text for w in ("parameter", "invalid", "missing", "参数", "缺少")):
            return "parameter"
        if any(w in text for w in ("auth", "key", "permission", "forbidden", "鉴权", "无权限")):
            return "authentication"
        if any(w in text for w in ("limit", "quota", "unavailable", "busy", "限流", "繁忙")):
            return "resource"
        return "unknown"

    def handle(self, error: BaseException, context: dict | None = None) -> dict:
        kind = self.classify(error)
        out = {"success": False, "kind": kind, "error": self.USER_TEXT[kind],
               "retryable": kind in ("network", "resource")}
        if kind == "network":
            out["retry_after"] = 5
        if kind == "parameter":
            out["suggestion"] = "检查参数名与类型，或先向用户确认缺失信息"
        if context:
            out["tool"] = context.get("tool")
        return out


class ToolExecutor:
    """注册工具 + 校验 + 熔断重试 + 错误分类，统一返回结构化结果。"""

    def __init__(self, max_retries: int = 3, failure_threshold: int = 5, reset_timeout: float = 60.0):
        self.tools: dict[str, dict] = {}
        self.retry = ExponentialBackoffRetry(max_retries=max_retries)
        self.error_handler = ErrorHandler()
        self._breakers: dict[str, CircuitBreaker] = {}
        self._breaker_args = (failure_threshold, reset_timeout)

    def register_tool(self, tool_def: dict, func) -> tuple[bool, str]:
        ok, message = validate_tool_definition(tool_def)
        if not ok:
            return False, message
        name = tool_def["name"]
        self.tools[name] = {"definition": tool_def, "function": func}
        self._breakers[name] = CircuitBreaker(*self._breaker_args)   # 一个工具一个熔断器
        return True, f"已注册 {name}"

    def tool_schemas(self) -> list[dict]:
        """交给模型的就是这份，函数对象不进去。"""
        return [t["definition"] for t in self.tools.values()]

    def execute_tool(self, tool_name: str, params: dict) -> dict:
        if tool_name not in self.tools:
            return {"success": False, "error": f"工具'{tool_name}'未注册", "retryable": False}
        tool = self.tools[tool_name]
        ok, errors, cleaned = validate_parameters(params or {}, tool["definition"])
        if not ok:
            return {"success": False, "error": "参数验证失败", "details": errors, "retryable": False}
        breaker = self._breakers[tool_name]
        try:
            result = breaker.execute(lambda: self.retry.retry(tool["function"], **cleaned))
        except Exception as exc:                  # noqa: BLE001 - 统一分类后回给模型
            return self.error_handler.handle(exc, {"tool": tool_name})
        out = {"success": True, "result": result, "tool": tool_name}
        # 注意：不能拿 len 比——清洗会补上 default，长度可能恰好相等，用集合差才对
        dropped = sorted(set(params or {}) - set(tool["definition"]["parameters"]["properties"]))
        if dropped:
            out["warnings"] = [f"忽略了未定义参数: {dropped}"]
        return out


def _selftest() -> int:
    weather = {
        "name": "get_weather",
        "description": "获取指定城市在特定日期的天气信息",
        "parameters": {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "城市名称"},
                "date": {"type": "string", "description": "今天/明天/后天",
                         "enum": ["今天", "明天", "后天"], "default": "今天"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10},
                "verbose": {"type": "boolean"},
            },
            "required": ["city"],
        },
    }

    assert validate_tool_definition(weather)[0] is True
    assert validate_tool_definition({"name": "x"})[0] is False

    ok, errs, cleaned = validate_parameters({"city": "北京", "date": "今天"}, weather)
    assert ok and cleaned["city"] == "北京", errs

    ok, errs, _ = validate_parameters({}, weather)
    assert not ok and any("缺少必填参数: city" in e for e in errs)

    ok, errs, _ = validate_parameters({"city": "北京", "limit": 3.5}, weather)
    assert not ok and any("应为integer" in e for e in errs), errs

    ok, errs, _ = validate_parameters({"city": "北京", "date": "下周"}, weather)
    assert not ok and any("enum" in e or "中的一个" in e for e in errs), errs

    ok, errs, _ = validate_parameters({"city": "北京", "limit": True}, weather)
    assert not ok, "bool 当 integer 用必须被拦下"

    ex = ToolExecutor()
    ok, _ = ex.register_tool(weather, lambda city, date="今天": {"city": city, "date": date})
    assert ok
    hit = ex.execute_tool("get_weather", {"city": "北京"})
    assert hit["success"] and hit["result"]["date"] == "今天", hit

    dropped = ex.execute_tool("get_weather", {"city": "北京", "nonsense": 1})
    assert dropped["success"] and dropped.get("warnings"), dropped

    bad = ex.execute_tool("get_weather", {"date": "今天"})
    assert not bad["success"] and bad.get("details"), bad

    def flaky():
        raise ConnectionError("API连接超时")
    ex2 = ToolExecutor(max_retries=3, failure_threshold=2, reset_timeout=0.01)
    ex2.register_tool({"name": "flaky", "description": "总是超时",
                       "parameters": {"type": "object", "properties": {}}}, flaky)
    r = ex2.execute_tool("flaky", {})
    assert r["success"] is False and r["retryable"] is True and r["kind"] == "network", r
    r2 = ex2.execute_tool("flaky", {})
    assert r2["success"] is False, r2
    assert ex2._breakers["flaky"].state == "open", ex2._breakers["flaky"].state

    print("OK selftest passed")
    return 0


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        raise SystemExit(_selftest())
    print(__doc__)
