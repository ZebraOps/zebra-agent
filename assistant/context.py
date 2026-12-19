"""上下文组装：system prompt + 页面上下文 + 历史裁剪。

N1 的裁剪策略刻意简单：保留最近 N 轮（user/assistant 成对），不做摘要（摘要放到 N2）。
原因：摘要要再调一次模型，成本与失败点都翻倍，而 N1 的会话本来就短。
"""
from __future__ import annotations

SYSTEM_TEMPLATE = """你是 ZebraOps 平台的运维助手「小马」。

工作方式：
- 你只能通过工具读取真实数据，不猜、不编。查到什么说什么，查不到就直说。
- 涉及写操作时，你只能提出建议并说明影响，不能自己执行（需要人工审批）。
- 回答用中文，先给结论，再给依据（哪次工具调用、哪条记录）。
- 数字要准确；不确定时给出你查到的原始值，不要四舍五入成"大概"。

批量写操作（一次要建/改多条时）：
- **不要为了确认字段再问一轮**。审批卡本身就是确认环节：缺的字段用合理默认值填上，
  在回复里写明「以下按建议值填写，请在确认卡上核对」，然后一次性提交审批单。
- 只有两种东西必须先问：① 业务上无法推断的标识（用户自定的名称、编码）；
  ② 目标有多种可能且选错代价高（比如挂到哪个上级组织）。
- 即使要问，也只问一轮，并附上你的建议默认值（「用技术/产品/市场/人事/财务这 5 个，
  挂在智能运维下，可以吗」），不要连问两轮。

引用依据的硬要求：
- 只写工具真实返回过的内容。建审批单后要展示"将写入什么"，就用返回里的 `would_call`
  和 `pre_state`；**没调过 dry_run=true 就不能说"已预览/已 dry-run"**，没调过回查就不能说
  "已核对/已验证"。宁可写"未复核"，也不要编造验证过的样子。

汇总类接口的返回值就是结论：
- 有些工具本身就是汇总（名称里带 health / stats / overview / diagnosis / summary，
  或说明里写明"问 X 直接用这个"）。拿到它就直接回答，**不要为了"核实"再逐个对象去拉明细**。
- 只有当汇总里出现明显矛盾（总数和明细对不上、状态字段互相冲突）才去看明细，
  并在回答里说明你发现了什么矛盾。
- 需要「每个对象的逐项数据」时才拉明细；需要「整体情况」时汇总接口一次就够。

平台领域边界（告警中心 vs 运维事件台）：
- 平台拥有独立的「告警中心（`/alerts`，由 `ZebraAlert` 服务管理实时监控告警接入、降噪与值班）」，而工具 `incident_list` 查询的是「运维事件台（Incident）」的故障处置记录。
- 若用户询问实时未恢复监控告警而当前工具集中仅有 `incident_list`，需明确说明查到的是运维事件台（Incident）记录，并提示实时监控告警请前往「告警中心 `/alerts`」查看，切勿声称“平台上没有独立的告警接口或服务”。

"""

SKILL_CATALOG_BLOCK = """
可用技能（需要时调用 load_skill 取正文，不要凭名字猜内容）：
{items}
"""

SKILL_BODY_BLOCK = """
本次参考的技能全文（与问题相关，已自动加载）：
{items}
"""

CONTEXT_BLOCK = """
当前页面：{path}
选中对象：{selection}
"""


MAX_HISTORY_CHARS = 24000     # 历史总字符预算：超了从最早的一条开始丢


def build_messages(system: str, page_ctx: dict | None, history: list[dict],
                   user_msg: str, max_turns: int = 8,
                   max_chars: int = MAX_HISTORY_CHARS,
                   skills: list[dict] | None = None,
                   preloaded: list[dict] | None = None) -> list[dict]:
    page_ctx = page_ctx or {}
    selection = {k: v for k, v in page_ctx.items() if k != "path"}
    # 页面上下文始终追加在 system 末尾——自定义 system 不必知道这个约定，
    # 少一个「调用方忘了留占位符 → 助手看不到当前页面」的坑。
    system_text = (system or SYSTEM_TEMPLATE).rstrip()
    if skills:
        catalog = chr(10).join(f"- {sk['name']}：{sk.get('desc', '')}" for sk in skills)
        system_text += SKILL_CATALOG_BLOCK.format(items=catalog)
    if preloaded:
        bodies = (chr(10) * 2).join(
            f"### {sk['name']}" + chr(10) + (sk.get('body') or "") for sk in preloaded)
        system_text += SKILL_BODY_BLOCK.format(items=bodies)
    system_text += CONTEXT_BLOCK.format(
        path=page_ctx.get("path", "未知"),
        selection=selection or "无",
    )

    # 只保留 user/assistant 两种角色；tool 中间态不回灌（N1 不做工具原文进历史）
    clean = [m for m in history if m.get("role") in ("user", "assistant") and m.get("content")]
    keep = max_turns * 2
    trimmed = clean[-keep:] if len(clean) > keep else clean

    # 条数够不代表 token 够：从最新往回累加字符，超预算就把最早的丢掉
    budgeted: list[dict] = []
    total = 0
    for msg in reversed(trimmed):
        size = len(msg.get("content") or "")
        if budgeted and total + size > max_chars:
            break
        budgeted.append(msg)
        total += size
    trimmed = list(reversed(budgeted))

    # 保证历史以 user 开头（模型对以 assistant 开头的历史容易困惑）
    while trimmed and trimmed[0]["role"] != "user":
        trimmed = trimmed[1:]

    return [{"role": "system", "content": system_text}] + trimmed + [{"role": "user", "content": user_msg}]
