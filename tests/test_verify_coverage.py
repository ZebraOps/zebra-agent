"""验证规则覆盖率：每个写操作要么有规则，要么明确标注「不可验证」。

这条测试是「所有写操作都补齐」的机器保证 —— 以后 catalog 新增写操作，
忘了配规则就会 here 挂掉，而不是悄悄变成 unverified。
"""
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def _catalog():
    return yaml.safe_load((ROOT / "tools" / "catalog.yaml").read_text(encoding="utf-8"))


def _generated():
    return yaml.safe_load((ROOT / "tools" / "verify_rules.generated.yaml").read_text(encoding="utf-8"))


def _handwritten():
    data = yaml.safe_load((ROOT / "tools" / "verify_rules.yaml").read_text(encoding="utf-8"))
    return {(r["tool"], r["action"]): r for r in (data.get("rules") or [])}


def test_every_write_action_is_covered():
    writes = {(t["name"], a["id"]) for t in _catalog()["tools"] for a in t["actions"]
              if a["risk"] != "read"}
    gen = _generated()
    covered = {(r["tool"], r["action"]) for r in gen["rules"]}
    covered |= {(u["tool"], u["action"]) for u in gen.get("unverifiable") or []}
    covered |= set(_handwritten())
    missing = sorted(writes - covered)
    assert not missing, f"这些写操作没有验证规则：{missing}"


def test_unverifiable_has_reason():
    for u in _generated().get("unverifiable") or []:
        assert u.get("reason"), f"{u['tool']}.{u['action']} 标了不可验证但没写原因"


def test_strong_rules_assert_something_concrete():
    for r in _generated()["rules"]:
        if r.get("strength") not in ("strong", "medium"):
            continue
        expect = r["expect"]
        concrete = ("equals" in expect or "equals_from_body" in expect
                    or "list_field" in expect or expect.get("http_status") == 404
                    or "list_contains_from_params" in expect
                    or "list_not_contains_from_params" in expect
                    or "equals_from_result_id" in expect)
        assert concrete, f"{r['tool']}.{r['action']} 标 strong 却没有具体断言：{expect}"


def test_generated_rules_dry_check():
    """规则引用的动作必须真实存在于 catalog（防止改名后规则悬空）。"""
    cat = {(t["name"], a["id"]) for t in _catalog()["tools"] for a in t["actions"]}
    gen = _generated()
    for r in gen["rules"]:
        assert (r["tool"], r["action"]) in cat, r
        then = r.get("then") or {}
        if then.get("action"):
            assert (then["tool"], then["action"]) in cat, r
