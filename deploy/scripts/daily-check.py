#!/usr/bin/env python3
"""每日自检 → 飞书简报（给 Hermes cron 用的脚本模式）。

做的事：
  1. 跑 deploy/scripts/check-all.py --e2e（静态 + 单测 + 权限矩阵 + 三条只读 E2E）
  2. 把输出压成一条短消息：一行结论 + 失败项明细 + 耗时
  3. 全绿时只发一行（不刷屏）；有失败时带上失败项最后几行日志

前置：本地栈已在跑（start-hidden.ps1）。栈没起来时脚本会明确说「栈没起」，
而不是报一堆权限 403 —— 否则每天早上都会收到无意义的红。
"""
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

AGENT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHECK_ALL = os.path.join(AGENT, "deploy", "scripts", "check-all.py")
BASE = os.environ.get("BASE", "http://127.0.0.1:4120")


def stack_alive() -> bool:
    try:
        with urllib.request.urlopen(BASE + "/", timeout=5) as r:
            return r.status < 500
    except urllib.error.HTTPError as e:
        return e.code < 500
    except Exception:  # noqa: BLE001
        return False


def main() -> int:
    if not stack_alive():
        print("⚠️ ZebraOps 每日自检跳过：本地栈没起来（%s 不可达）" % BASE)
        print("   处理：运行 deploy/local/start-hidden.ps1 后手动跑一次 check-all")
        return 0

    t0 = time.time()
    try:
        p = subprocess.run([sys.executable, CHECK_ALL, "--e2e"], cwd=AGENT,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="ignore", timeout=1500)
        out = (p.stdout or "") + (p.stderr or "")
        code = p.returncode
    except subprocess.TimeoutExpired:
        print("❌ ZebraOps 每日自检超时（>25 分钟），请手动跑 check-all.py 排查")
        return 1
    sec = time.time() - t0

    lines = [ln.rstrip() for ln in out.splitlines() if ln.strip()]
    # 末尾的「N 项全部通过 / N 项失败」是 check-all 自己的总结，不算检查项
    rows = [ln for ln in lines
            if ln.startswith(("✅ ", "❌ ")) and "项全部通过" not in ln and "项失败" not in ln]
    fails = [ln for ln in rows if ln.startswith("❌ ")]
    ok_count = len(rows) - len(fails)
    total = len(rows)

    if code == 0 and not fails:
        print(f"✅ ZebraOps 自检全绿（{ok_count}/{total} 项，{sec:.0f}s）")
        for ln in rows:
            print("   " + ln.split("  ")[0])
        return 0

    # 有失败：结论 + 失败项 + 该项的最后几行
    print(f"❌ ZebraOps 自检有 {len(fails)} 项失败（{ok_count}/{total} 通过，{sec:.0f}s）")
    print()
    for f in fails:
        print(f.replace("❌ ", "• ", 1))
    # 抓失败项下面的缩进日志（check-all 用 5 空格缩进打印 tail）
    detail = [ln for ln in lines if ln.startswith("     ")][:12]
    if detail:
        print()
        print("失败详情（尾部日志）：")
        for ln in detail:
            print(ln[5:][:160])
    return 1


if __name__ == "__main__":
    sys.exit(main())
