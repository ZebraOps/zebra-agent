#!/usr/bin/env python3
"""把「验证规则真实覆盖率」推到 VictoriaMetrics，供面板与告警使用。

为什么单独推：verify-coverage-report.py 是跑一次看一次的报告，没有时间序列；
「覆盖率下降」这种问题只有变成指标、有历史，才看得出是哪天开始掉的。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request

VM = os.environ.get("ZEBRA_VM_URL", "http://127.0.0.1:8428")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def coverage() -> dict:
    out = subprocess.run(
        [sys.executable, os.path.join(REPO, "deploy", "scripts", "verify-coverage-report.py"), "--json"],
        capture_output=True, text=True, timeout=120,
    )
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout)[:300])
    return json.loads(out.stdout)


def push(lines: list[str]) -> None:
    body = "\n".join(lines).encode()
    req = urllib.request.Request(f"{VM}/api/v1/import/prometheus", data=body, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        if r.status != 204:
            raise RuntimeError(f"VM import HTTP {r.status}")


def main() -> int:
    d = coverage()
    ts = int(time.time() * 1000)
    lines = []
    total = 0
    for cat in ("live", "runnable", "fixture", "async"):
        n = len(d.get(cat) or [])
        total += n
        lines.append(f'zebra_verify_rules{{category="{cat}"}} {n} {ts}')
    lines.append(f"zebra_verify_rules_total {total} {ts}")
    push(lines)
    print(f"✅ 已推送验证覆盖：live={len(d.get('live', []))} total={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
