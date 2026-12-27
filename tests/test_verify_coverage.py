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
                    or "list_contains_any_from_body" in expect
                    or "list_contains_any_from_body_list" in expect
                    or "list_not_contains_any_from_body_list" in expect
                    or "list_item_equals_from_body" in expect
                    or "list_item_equals_from_body" in expect
                    or "list_not_contains_from_params" in expect
                    or "equals_from_result_id" in expect
                    or "recent_within_seconds" in expect
                    # CICD 的「不存在」走 HTTP 200 + body.code=404，
                    # 删除类规则的 body_code 就是它的 404 等价物
                    or "body_code" in expect)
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


def test_no_rule_points_at_missing_action():
    """三个规则文件合并后，任何一条都不许指向 catalog 里不存在的动作。

    实测踩过：`rbac_roles.update` 早改名成 `update_one`，而 verify_rules.auto.yaml 里
    还留着旧名字。悬空规则不会报错——运行时永远匹配不上，等于这个写操作静默变成「未验证」。
    """
    cat = {(t["name"], a["id"]) for t in _catalog()["tools"] for a in t["actions"]}
    merged = dict(_handwritten())
    for r in _generated()["rules"]:
        merged.setdefault((r["tool"], r["action"]), r)
    auto = ROOT / "tools" / "verify_rules.auto.yaml"
    if auto.exists():
        for r in (yaml.safe_load(auto.read_text(encoding="utf-8")) or {}).get("rules") or []:
            merged.setdefault((r["tool"], r["action"]), r)
    dangling = sorted(k for k in merged if k not in cat)
    assert not dangling, f"这些规则指向了 catalog 里不存在的动作（改名后忘了跟）：{dangling}"


def test_rule_then_action_exists():
    """规则的 then 动作必须真实存在，否则验证永远返回 unverified。"""
    cat = {(t["name"], a["id"]) for t in _catalog()["tools"] for a in t["actions"]}
    bad = []
    merged = dict(_handwritten())
    for r in _generated()["rules"]:
        merged.setdefault((r["tool"], r["action"]), r)
    for key, r in merged.items():
        then = r.get("then") or {}
        if then and not then.get("action"):
            bad.append((key, "then.action 为空"))
        elif then and (then.get("tool"), then.get("action")) not in cat:
            bad.append((key, f"then={then.get('tool')}.{then.get('action')} 不存在"))
    assert not bad, bad


def test_weak_rules_bounded_at_25():
    """第二期 #10 质量门禁：weak 验证规则总数必须压降至 <= 25 条，且每条均有客观原因 note。"""
    gen = _generated()
    weaks = [r for r in gen["rules"] if r.get("strength") == "weak"]
    assert len(weaks) <= 25, f"weak 验证规则回升至 {len(weaks)} 条（上限 25）：{[(r['tool'], r['action']) for r in weaks]}"
    for r in weaks:
        assert r.get("note"), f"weak 规则 {r['tool']}.{r['action']} 缺少只能 weak 的原因说明"
