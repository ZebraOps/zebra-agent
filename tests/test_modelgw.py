import types

from assistant.modelgw import ModelConfig, ModelGateway


class FakeUsage:
    prompt_tokens = 120
    completion_tokens = 30


class FakeCompletions:
    def create(self, **kw):
        msg = types.SimpleNamespace(content="集群里有 8 个 pod", tool_calls=None)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=FakeUsage())


class FakeClient:
    def __init__(self, **kw):
        self.chat = types.SimpleNamespace(completions=FakeCompletions())


def test_chat_returns_content_and_cost(monkeypatch):
    monkeypatch.setattr("assistant.modelgw.OpenAI", FakeClient)
    rec = []
    gw = ModelGateway(ModelConfig("deepseek", "deepseek-chat", "https://x/v1", "k", 0.001, 0.002, 2048),
                      recorder=rec.append)
    r = gw.chat([{"role": "user", "content": "集群有几个 pod"}])
    assert r.content == "集群里有 8 个 pod"
    assert r.prompt_tokens == 120 and r.completion_tokens == 30
    assert round(r.cost, 6) == round((120 * 0.001 + 30 * 0.002) / 1000, 6)
    assert rec and rec[0]["status"] == "ok"


def test_tool_calls_normalized(monkeypatch):
    class C2(FakeCompletions):
        def create(self, **kw):
            tc = types.SimpleNamespace(id="call_1", function=types.SimpleNamespace(
                name="cicd_k8s", arguments='{"action":"get_pods","params":{"id":1}}'))
            msg = types.SimpleNamespace(content="", tool_calls=[tc])
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=FakeUsage())

    monkeypatch.setattr("assistant.modelgw.OpenAI",
                        lambda **kw: types.SimpleNamespace(chat=types.SimpleNamespace(completions=C2())))
    gw = ModelGateway(ModelConfig("deepseek", "m", "https://x/v1", "k", 0, 0, 2048))
    r = gw.chat([{"role": "user", "content": "x"}])
    assert r.tool_calls[0]["name"] == "cicd_k8s"
    assert r.tool_calls[0]["args"]["action"] == "get_pods"


def test_bad_json_arguments_do_not_crash(monkeypatch):
    class C3(FakeCompletions):
        def create(self, **kw):
            tc = types.SimpleNamespace(id="call_1", function=types.SimpleNamespace(name="t", arguments="{not json"))
            msg = types.SimpleNamespace(content="", tool_calls=[tc])
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=FakeUsage())

    monkeypatch.setattr("assistant.modelgw.OpenAI",
                        lambda **kw: types.SimpleNamespace(chat=types.SimpleNamespace(completions=C3())))
    gw = ModelGateway(ModelConfig("p", "m", "https://x/v1", "k", 0, 0, 512))
    r = gw.chat([{"role": "user", "content": "x"}])
    assert r.tool_calls[0]["args"]["_raw"] == "{not json"


def test_error_is_recorded(monkeypatch):
    class Boom:
        def __init__(self, **kw):
            self.chat = types.SimpleNamespace(completions=self)

        def create(self, **kw):
            raise RuntimeError("401 unauthorized")

    monkeypatch.setattr("assistant.modelgw.OpenAI", Boom)
    rec = []
    gw = ModelGateway(ModelConfig("p", "m", "https://x/v1", "k", 0, 0, 512), recorder=rec.append)
    try:
        gw.chat([{"role": "user", "content": "x"}])
    except RuntimeError:
        pass
    assert rec and rec[-1]["status"] == "error" and "401" in rec[-1]["error"]
