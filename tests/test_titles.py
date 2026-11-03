"""会话标题摘要的回归测试。

背景：标题由小模型起，模型会偷懒把**答案**当标题交回来。
线上真实出现过 4 条：
  - 会话 #214/215/216 标题「集群里有 8 个 pod」（答案原文）
  - 会话 #208/219 标题「好」（没有信息量）
这组测试锁住三条挡板，避免换模型后重新出现。
"""
from assistant import titles


class _GW:
    """假模型网关：固定返回一段文本。"""

    def __init__(self, content: str):
        self.content = content
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1

        class _R:
            pass

        r = _R()
        r.content = self.content
        return r


def test_answer_as_title_is_rejected():
    """标题等于答案原文 → 返回空串，交给上游退回「首条消息前 20 字」。"""
    gw = _GW("集群里有 8 个 pod")
    got = titles.summarize(gw, "集群有几个 pod", "集群里有 8 个 pod：coredns、kube-proxy 等 8 个。")
    assert got == ""


def test_too_short_title_is_rejected():
    """「好」「已」这类等于没有标题。"""
    assert titles.summarize(_GW("好"), "建个会话", "好") == ""
    assert titles.summarize(_GW("已处理"), "建个会话", "已处理完毕") == ""


def test_title_unrelated_to_question_is_rejected():
    """问「记一下这个会话」却给「集群里有 8 个 pod」：与问题无共同实词 → 拒。"""
    gw = _GW("集群里有 8 个 pod")
    got = titles.summarize(gw, "记一下这个会话", "好的，已记录到记忆库。")
    assert got == ""


def test_good_title_is_kept():
    """正常标题（与问题同主题、不是答案片段）要留下。"""
    gw = _GW("查集群 Pod 数量")
    got = titles.summarize(gw, "集群有几个 pod", "集群里有 8 个 pod：coredns、kube-proxy……")
    assert got == "查集群 Pod 数量"


def test_quotes_and_trailing_punctuation_are_stripped():
    assert titles.summarize(_GW("「查集群 Pod 数量」"), "集群有几个 pod", "8 个 pod") == "查集群 Pod 数量"


def test_model_error_falls_back_to_empty():
    """网关抛异常不能把对话搞坏：返回空串即可。"""

    class _Bad:
        def chat(self, messages, **kwargs):
            raise RuntimeError("boom")

    assert titles.summarize(_Bad(), "查 pod", "8 个") == ""


def test_english_question_does_not_trigger_core_rule():
    """纯英文问题没有汉字实词，跳过第 3 条挡板（否则英文会话永远起不了标题）。"""
    gw = _GW("检查 pod 状态")
    assert titles.summarize(gw, "how many pods are running", "8 pods") == "检查 pod 状态"
