from eval.run_eval import run_eval


def test_eval_all_pass():
    summary = run_eval()
    failed = [d for d in summary["details"] if not d["ok"]]
    assert summary["total"] >= 10
    assert not failed, f"未通过：{failed}"
    assert summary["passed"] == summary["total"]
