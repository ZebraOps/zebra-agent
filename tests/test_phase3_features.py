"""第三期核心功能回归测试：四层爆炸半径透视、20+ 标准预案与技能包、主备模型自动降级。"""
from __future__ import annotations

import types
from pathlib import Path
from unittest.mock import patch

from agent_api.asset_pack import STANDARD_PACK
from assistant.modelgw import ModelConfig, ModelGateway

ROOT = Path(__file__).resolve().parents[1]


def test_standard_pack_has_20_playbooks_and_valid_dag_groups():
    assert len(STANDARD_PACK) >= 20, f"标准预案包不足 20 条：{len(STANDARD_PACK)}"
    pb_names = {x["playbook_name"] for x in STANDARD_PACK}
    job_names = {x["job"]["name"] for x in STANDARD_PACK}
    assert len(pb_names) == len(STANDARD_PACK), "存在重复的 playbook_name"
    assert len(job_names) == len(STANDARD_PACK), "存在重复的 job_name"

    # 校验并发组连续且并发组内不含 approval 节点（与 ZebraJob runner._plan_units 一致）
    for item in STANDARD_PACK:
        steps = item["job"]["steps"]
        assert len(steps) >= 2
        seen_groups: set[str] = set()
        i = 0
        while i < len(steps):
            g = str(steps[i].get("group") or "").strip()
            if not g:
                i += 1
                continue
            assert g not in seen_groups, f"{item['playbook_name']} 并发组 {g} 不连续"
            grp_steps = []
            while i < len(steps) and str(steps[i].get("group") or "").strip() == g:
                grp_steps.append(steps[i])
                i += 1
            assert not any(s.get("type") == "approval" for s in grp_steps), f"{item['playbook_name']} 并发组含 approval"
            seen_groups.add(g)


def test_skills_directory_contains_expanded_troubleshooting_skills():
    skill_files = list((ROOT / "skills").glob("*/SKILL.md"))
    assert len(skill_files) >= 10, f"排障技能文件数不足：{len(skill_files)}"


def test_model_gateway_retries_once_then_fails_over_to_backup_model():
    records: list[dict] = []
    backup = ModelConfig(
        provider="stub",
        model="stub-backup",
        base_url="http://127.0.0.1:4199/v1",
        api_key="none",
        cost_in=0.0001,
        cost_out=0.0002,
    )
    primary = ModelConfig(
        provider="deepseek",
        model="primary-broken",
        base_url="http://127.0.0.1:4198/v1",
        api_key="none",
        cost_in=0.002,
        cost_out=0.008,
        fallback=backup,
    )

    call_log: list[str] = []

    def fake_create(**kwargs):
        m = kwargs["model"]
        call_log.append(m)
        if m == "primary-broken":
            raise RuntimeError("HTTP 502 Bad Gateway")
        msg = types.SimpleNamespace(content="由备选模型成功回答", tool_calls=None, reasoning_content="")
        usage = types.SimpleNamespace(prompt_tokens=100, completion_tokens=50,
                                      prompt_cache_hit_tokens=0, prompt_cache_miss_tokens=100)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=usage)

    gw = ModelGateway(primary, recorder=records.append)
    with patch("time.sleep", return_value=None), patch("assistant.modelgw.OpenAI") as mock_cls:
        gw._client.chat.completions.create = fake_create  # type: ignore[method-assign]
        fb_inst = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=fake_create))
        )
        mock_cls.return_value = fb_inst
        res = gw.chat([{"role": "user", "content": "排查 5xx"}])

    # 主模型先试 1 次 + 重试 1 次 = 2 次，随后自动切备选模型 1 次
    assert call_log == ["primary-broken", "primary-broken", "stub-backup"]
    assert res.content == "由备选模型成功回答"
    assert res.fallback_from == "primary-broken"
    ok_recs = [r for r in records if r["status"] == "ok"]
    assert len(ok_recs) == 1 and ok_recs[0]["fallback_from"] == "primary-broken"
