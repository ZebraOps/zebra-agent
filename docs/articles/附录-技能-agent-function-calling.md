---
title: 附录 · 技能 agent-function-calling
note: 本文附件，随《48 个工具、4.1 万字符》一起发布
created: 2026-11-12
---

> 这是本文改造所用的技能全文（SKILL.md），复制自 `~/.hermes/skills/software-development/agent-function-calling/`。
> 目录结构：`SKILL.md` + `scripts/tool_executor.py`（随本附录一并放在同目录）。

---

# Function Calling: 工具定义、参数校验与执行

把「模型决定调什么工具」这件事接到真实函数上：定义工具、校验参数、执行、把失败分类后回给模型。
本技能是**与厂商无关**的中间层设计（来自菜鸟教程《工具调用》），不涉及各家 API 的 tool schema 差异，
也不涉及 MCP 协议（那部分见 `mcp-server-authoring`）。`scripts/tool_executor.py` 只用标准库。

## When to Use

- 要给 agent 加工具，不知道该把校验/重试/错误处理写在哪一层
- 模型返回的工具参数有时缺字段、类型不对、带多余字段，直接塞进函数就抛异常
- 工具调用超时/限流把整轮对话拖死，需要退避与熔断
- 要把工具执行结果统一成 `{success, result | error, retryable, suggestion}` 再交回模型

## Prerequisites

- `python3`（脚本零依赖，`random`/`time`/`json` 即可）
- 无 API key：本技能只做**执行侧**，模型侧由调用方提供

## How to Run

把脚本拷到工程里，通过 `terminal` 工具跑自检：

```bash
python3 scripts/tool_executor.py --selftest
```

自检覆盖：定义校验、参数校验（必填/类型/范围/枚举/多余字段）、退避重试、熔断三态、
错误分类、`ToolExecutor.execute()` 的成功与两种失败路径。

## Quick Reference

| 组件 | 职责 | 关键约定 |
|---|---|---|
| `validate_tool_definition(def)` | 定义完整性 | 必填 `name` / `description` / `parameters`，`parameters` 要有 `properties` |
| `validate_parameters(params, def)` | 参数校验 | 必填 → 类型 → 范围 → 枚举 → 多余字段，一次收集全部错误 |
| `ExponentialBackoffRetry` | 退避重试 | `min(base * 2**attempt + jitter, max_delay)`，只重试可重试错误 |
| `CircuitBreaker` | 熔断 | `closed / open / half-open`，按工具维度，不按全局 |
| `ErrorHandler` | 错误分类 | 网络 / 参数 / 鉴权 / 资源 / 未知 → 可读文案 + `retryable` |
| `ToolExecutor` | 组装 | `register_tool(name, def, func)` / `execute_tool(name, params)` |

## Procedure

1. **写工具定义**（模型看的说明书，不是给自己看的注释）。`description` 写清「做什么、什么时候用、返回什么」；
   每个参数都带 `description`，有限取值用 `enum`，可选参数给 `default`，数值给 `minimum`/`maximum`：
   ```python
   weather_tool = {
       "name": "get_weather",
       "description": "获取指定城市在特定日期的天气，含温度、湿度、风速和天气状况",
       "parameters": {
           "type": "object",
           "properties": {
               "city": {"type": "string", "description": "完整城市名，如'北京市'，不要用简称"},
               "date": {"type": "string", "description": "日期，'YYYY-MM-DD' 或 今天/明天/后天",
                        "enum": ["今天", "明天", "后天"]},
           },
           "required": ["city"],
       },
   }
   ```
2. **先校验定义**再上线：`validate_tool_definition(weather_tool)`。少字段的定义模型永远调不对，
   而错误会表现成「模型不听话」，很难查。
3. **参数校验一次报全**：不要第一处错误就 return，把必填、类型、范围、枚举、多余字段的错误一起收集，
   上层才能一次问清或用默认值补。
4. **执行前套两层保护**：`breaker.execute(lambda: retry.retry(func, **params))`。顺序不能反——
   重试包在内层，熔断才统计得到「这一轮到底失败了」。
5. **失败分类后再回模型**：返回 `{success: False, error: <人话>, retryable: bool, suggestion: <下一步>}`。
   模型拿到 `retryable=true` 才会重试；拿到 `suggestion` 才知道该向用户追问什么。
6. **只把工具的 schema 列表交给模型**（`executor.tool_schemas()`），**函数对象不要进 prompt**。

## 工具太多时：目录 + load_tools（按需加载）

工具定义是每轮都要付的固定成本。实测一个 48 工具的目彔：全量 schema **4.17 万字符 ≈ 1.4 万 tokens / 轮**；
同一套对话改成按需加载后首轮 Prompt **2.7k tokens**（3 轮会话共 9.6k）。做法三步：

1. **常驻只留元工具 + 少数必用读工具**，其余工具只给「名字 + 一句话」目录（约 1.2k 字符）：
   ```
   - cicd_k8s_pods：Pod 列表与异常
   ```
   目录写在 system prompt，**不带 parameters**，模型知道有什么但不付 schema 的 token。
2. **一个 `load_tools(names=[…] | query="关键词" | domain="…")` 元工具**负责把对应工具的完整
   schema 加挂到本轮；关键词匹配在本地字符串上做（名字权重 3、描述权重 2），不花 token。
3. **会话级记住已加挂的工具**：工具集通常每轮重建，不记住就是「第二轮突然调不到」，
   模型只能反复 load，省下的 token 又赔回去。进程内 dict + TTL 就够。

两条配套硬约束：
- **dispatch 要拦未加载的工具**，返回 `tool_not_loaded` + 具体工具名 + “先 load_tools(...)”；
  否则模型掘名字直调，按需加载就只剩提示作用。
- **给一个字符预算常量**（如 12000 字符≈不可约 4k tokens）：整域装得下就直接装（零往返），
  超了退最小集。不要每个页面写一个特例。

取舍：按需加载多一次模型往返（约 2.7k prompt + 一次工具结果），所以**高频场景直接预装，
低频场景走目录**才算平衡；全部走目录反而变慢。

## Pitfalls

- **`bool` 是 `int` 的子类**：`isinstance(True, int)` 为真，先判 `bool` 再判 `integer`，否则 `true` 会被当成 1 通过校验。
- **`"number"` 要接受 `int` 和 `float`**，但 `"integer"` 不能接受 `float`——`1.0` 传进去会到下游才炸。
- **多余参数直接拒绝会打断前向兼容**：模型多发一个字段就整轮失败。要么静默丢弃并记日志，要么在定义里放开 `additionalProperties`。
- **只重试幂等工具**：查询可以重试，扣款/发消息/删除不行。`is_retryable()` 之外还要按工具标一次是否幂等。
- **熔断器按工具维度**：一个工具挂掉不该连带把其它工具也熔断（除非下游是同一个服务）。
- **默认值不等于校验通过**：参数缺失时先问用户，别拿 `今天` 之类默认值糊过去，用户问的是明天就答错了。
- **错误文案分两套**：回给模型的是「结构化 + 可执行」，回给用户的是人话（超时→「请求超时，请稍后重试」）。
- **按关键字分类错误一定要中英文都列**：`str(error)` 常被 SDK/网关本地化成「API连接超时」，
  只写 `timeout` 会全部落到 `unknown`，重试与熔断直接失效且不报错。
- **判断「有没有被丢弃的多余参数」要用集合差，不能比长度**：清洗时补 `default` 会把长度补回来，
  `len(cleaned) == len(params)` 恒成立，warning 永远不发。
- **参数修正要有边界**：格式转换（`"3"` → `3`）可以做，语义推断（把「下午」猜成 14:00）不要做。

## Verification

```bash
python3 scripts/tool_executor.py --selftest   # 预期最后一行 OK selftest passed
```

再补一条真实链路检查：把一个故意缺 `required` 字段的参数喂给 `execute_tool`，
应返回 `success=False` 且 `details` 里点名缺的是哪个参数——不是抛异常。
