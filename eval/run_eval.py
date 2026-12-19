"""N1 回归评测：跑真实工具链，断言数据形状。

用法：python eval/run_eval.py [--verbose]
退出码 0 = 全部通过；1 = 有失败（可直接进 CI）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from assistant.tools import build_toolset  # noqa: E402

GATEWAY = os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121")


def _token() -> str:
    import urllib.request
    user = os.environ.get("ADMIN_USER") or "admin"
    pw = os.environ.get("ADMIN_PASS") or os.environ.get("ZEBRA_ADMIN_PASSWORD") or "admin"
    req = urllib.request.Request(
        f"{GATEWAY}/rbac/login/access-token",
        data=json.dumps({"username": user, "password": pw}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)["data"]["token"]


def _resolve(obj, path: str):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _check(result: dict, expect: dict) -> list[str]:
    problems: list[str] = []
    if "error" in expect:
        if result.get("error") != expect["error"]:
            problems.append(f"期望 error={expect['error']}，实际 {result.get('error')}")
        return problems

    if "http_status" in expect and result.get("http_status") != expect["http_status"]:
        problems.append(f"http_status={result.get('http_status')} 期望 {expect['http_status']}")

    body = result.get("body") or {}
    if expect.get("body_has_key") and expect["body_has_key"] not in body:
        problems.append(f"body 缺键 {expect['body_has_key']}")

    if "json_path" in expect:
        val = _resolve(body, expect["json_path"])
        if val is None:
            problems.append(f"{expect['json_path']} 取不到")
        elif "at_least" in expect and float(val) < float(expect["at_least"]):
            problems.append(f"{expect['json_path']}={val} 小于 {expect['at_least']}")

    data = body.get("data")
    if "data_len_at_least" in expect:
        items = data if isinstance(data, list) else (data or {}).get("records") or (data or {}).get("items") or []
        if len(items) < expect["data_len_at_least"]:
            problems.append(f"data 长度 {len(items)} < {expect['data_len_at_least']}")
    if "data_contains_name" in expect:
        names = [str((p or {}).get("name")) for p in (data or [])] if isinstance(data, list) else []
        if not any(expect["data_contains_name"] in n for n in names):
            problems.append(f"data 里没有 {expect['data_contains_name']}")
    return problems


def run_eval(path: str | Path | None = None, verbose: bool = False) -> dict:
    path = Path(path) if path else ROOT / "eval" / "questions.yaml"
    cases = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("cases") or []
    ts = build_toolset(GATEWAY, _token(), allow_write=False, actor="xiaoma:eval")

    passed, details = 0, []
    for case in cases:
        problems: list[str] = []
        for step in case.get("steps", []):
            if "direct" in step:
                result = ts.dispatch(step["tool"], step["direct"])
            else:
                result = ts.dispatch(step["tool"], {
                    "action": step["action"],
                    "params": step.get("params") or {},
                    "query": step.get("query") or {},
                    "body": step.get("body"),
                })
            problems += _check(result, step.get("expect") or {})
            if verbose:
                print(f"    {case['id']} → {step['tool']}: "
                      f"{json.dumps(result, ensure_ascii=False)[:160]}")
        ok = not problems
        passed += ok
        details.append({"id": case["id"], "ok": ok, "problems": problems})
        print(f"[{'PASS' if ok else 'FAIL'}] {case['id']:<26} {case['question']}"
              + ("" if ok else f"  ← {'; '.join(problems)}"))

    total = len(cases)
    print(f"\n结果：{passed}/{total} 通过 ({round(passed * 100 / total) if total else 0}%)")
    return {"passed": passed, "total": total, "details": details}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    summary = run_eval(verbose=args.verbose)
    sys.exit(0 if summary["passed"] == summary["total"] else 1)
