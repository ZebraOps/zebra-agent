import pytest

from assistant import crypto, model_cli


@pytest.fixture(autouse=True)
def _cleanup():
    # 记下测试前的默认模型，测试结束后原样还原——不能硬编码成 stub
    with model_cli._conn() as c, c.cursor() as cur:
        cur.execute("SELECT id FROM agent_model WHERE is_default LIMIT 1")
        row = cur.fetchone()
    previous = row[0] if row else None
    yield
    with model_cli._conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM agent_model WHERE model LIKE '%%-test' OR provider LIKE 'prov-%%'")
        if previous:
            cur.execute("UPDATE agent_model SET is_default = false WHERE is_default")
            cur.execute("UPDATE agent_model SET is_default = true WHERE id = %s", (previous,))


def test_key_is_encrypted_at_rest():
    mid = model_cli.add("deepseek", "deepseek-chat-test", "https://api.deepseek.com/v1",
                        "sk-plain-123456", 0.001, 0.002, 2048)
    rows = model_cli.list_models()
    row = next(r for r in rows if r["id"] == mid)
    assert row["key_masked"].startswith("sk-***")
    assert row["key_masked"].endswith("3456")
    with model_cli._conn() as c, c.cursor() as cur:
        cur.execute("select key_cipher from agent_model where id=%s", (mid,))
        cipher = cur.fetchone()[0]
    assert "sk-plain-123456" not in cipher
    assert crypto.decrypt(cipher) == "sk-plain-123456"


def test_set_default_is_exclusive():
    a = model_cli.add("prov-x", "m-a", "https://x/v1", "k-a", 0, 0, 512)
    b = model_cli.add("prov-x", "m-b", "https://x/v1", "k-b", 0, 0, 512)
    model_cli.set_default(a)
    model_cli.set_default(b)
    defaults = [r["id"] for r in model_cli.list_models() if r["is_default"]]
    assert defaults == [b]
    assert model_cli.default_config().model == "m-b"


def test_disable_removes_from_default_pool():
    mid = model_cli.add("prov-y", "m-c", "https://x/v1", None, 0, 0, 512)
    model_cli.set_default(mid)
    model_cli.set_enabled(mid, False)
    assert all(r["id"] != mid for r in model_cli.list_models(only_enabled=True))
