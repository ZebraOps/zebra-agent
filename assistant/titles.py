"""会话标题自动摘要。

为什么不用首条消息当标题：一句话往往只说了半截（「看看这个」），
会话列表里十条有八条长得一样，翻历史全靠猜。

做法：第一条问答结束后，用同一条模型链要一个 ≤16 字的标题。
- 在后台线程里跑：请求已经返回给用户了，标题晚一秒补上不影响体验
- 失败就退回「首条消息前 20 字」，不许因为起标题把对话搞坏
- 只给 title 为空的会话起一次，不反复覆盖
"""
from __future__ import annotations

import logging
import threading

log = logging.getLogger("xiaoma.titles")

PROMPT = """给下面这段运维对话起一个标题。

要求：
- 不超过 16 个汉字（或 24 个字符），不要标点结尾，不要引号
- 说清「对什么做了什么」，例如：查 kube-system Pod、改 todo-service 探针、建后端岗位
- 只输出标题本身，不要解释

用户：{q}
助手：{a}
"""


# 判定「标题有没有指向用户问的东西」时忽略的虚词/量词。
# 只留实词才能区分「集群里有 8 个 pod」和「记一下这个会话」——两者共享的全是虚词。
_STOP = set("的了吗呢吧啊是有个里在和与就都也还很把被让给对从到要会能可以不我你他她它们这那些一下")


def _core(text: str) -> set:
    """取中文实词集合：只要汉字，去掉虚词。"""
    return {ch for ch in (text or "") if "\u4e00" <= ch <= "\u9fff"} - _STOP


def _clean(text: str) -> str:
    t = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    for ch in '「」""\'`#*':
        t = t.replace(ch, "")
    return t.strip().rstrip("。．.，,；;！!？? ")[:24]


def summarize(gw, question: str, answer: str) -> str:
    """同步调用：返回标题（可能为空串）。测试直接调它。

    一个必须挡住的失效模式：模型把**答案**原样当标题交回来
    （「集群里有 8 个 pod」这种），存进列表就完全看不出聊了什么。
    这种宁可退回「首条消息前 20 字」。
    """
    try:
        resp = gw.chat(messages=[
            {"role": "system", "content": "你只输出一个简短中文标题，不要标点，不要解释。"},
            {"role": "user", "content": PROMPT.format(q=question[:500], a=(answer or "")[:1200])},
        ])
        title = _clean(getattr(resp, "content", "") or "")
        body = (answer or "").strip()
        if not title:
            return ""
        # 下面三条都是为了挡住「问 A 答 B」式的假标题：
        # 1) 太短（「好」「已」）等于没标题
        if len(title) < 4:
            return ""
        # 2) 标题就是答案原文
        if body and (title in body or body.startswith(title)):
            return ""
        # 3) 标题和用户问的话没有共同实词 → 它描述的不是这次对话
        q_core, t_core = _core(question), _core(title)
        if q_core and t_core and not (q_core & t_core):
            return ""
        return title
    except Exception as exc:                          # noqa: BLE001
        print(f"[xiaoma] 标题摘要失败：{type(exc).__name__}: {exc}", flush=True)
        return ""


def summarize_async(make_gw, session_id: int, question: str, answer: str,
                    apply_title) -> None:
    """后台线程起标题；apply_title(session_id, title) 负责落库（只在 title 为空时写）。"""

    def run() -> None:
        try:
            title = summarize(make_gw(), question, answer)
            if not title:
                title = (question or "").strip()[:20]
            if title:
                apply_title(session_id, title)
        except Exception as exc:                      # noqa: BLE001
            print(f"[xiaoma] 后台起标题失败（session={session_id}）：{type(exc).__name__}: {exc}", flush=True)

    threading.Thread(target=run, name=f"title-{session_id}", daemon=True).start()
