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

# 如果这个脚本是从 Hermes 网关（它跑在 python 3.14 上，PYTHONPATH 指向自己的
# site-packages）转调过来的，子进程会继承那个 PYTHONPATH，3.11 的 .venv-mcp 会加载到
# 不兼容 ABI 的 pydantic_core（报 cannot import name 'ArgsKwargs'）。先清干净。
for _k in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "VIRTUAL_ENV_PROMPT"):
    os.environ.pop(_k, None)

AGENT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHECK_ALL = os.path.join(AGENT, "deploy", "scripts", "check-all.py")
LIVE_VERIFY = os.path.join(AGENT, "deploy", "scripts", "verify-rules-live.py")
BASE = os.environ.get("BASE", "http://127.0.0.1:4120")
SECRETS = os.path.join(AGENT, "deploy", "local", "secrets.env")
STACK_ENV = os.path.join(AGENT, "deploy", "local", "stack.env")


def load_secrets() -> None:
    """把 deploy/local/secrets.env 灌进环境变量。

    为什么必须有这一步：权限矩阵和活环境验证都要用 admin 登录，
    而登录口令从 2026-11-18 起不再是默认的 admin（被改过）。
    口令只存在这个 gitignored 文件里，脚本不写死——写死会在换口令那天
    让 08:00 自检静默变红（11-18 那次就是这么红的）。
    """
    # stack.env 里是 PG_PORT / PG_SERVER / PG_PASSWORD 这些"连得上"的前提，
    # secrets.env 里是登录口令。两个都要，顺序不能反——少了 stack.env，
    # 对账那一步会去连默认的 5432（本机 PG 发布在 15432），报「PG 不可用」。
    for path in (STACK_ENV, SECRETS):
        if not os.path.exists(path):
            continue
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line.startswith("export "):
                line = line[len("export "):]
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def stack_alive() -> bool:
    try:
        with urllib.request.urlopen(BASE + "/", timeout=5) as r:
            return r.status < 500
    except urllib.error.HTTPError as e:
        return e.code < 500
    except Exception:  # noqa: BLE001
        return False


def demo_stack_state() -> tuple[str, str]:
    """演示栈状态。

    判定规则刻意不把「没起」算失败：演示栈是给人看的时候才起的东西，
    每天因为「没起」报红，红就会被无视——那时候真出问题也没人看。
    危险状态是**部分在跑**（比如 12 个起着、alert 挂了），那说明有人在用但它是坏的。
    """
    try:
        q = subprocess.run(
            ["docker", "ps", "-a", "--filter", "name=demo-", "--format",
             "{{.Names}}\t{{.State}}\t{{.Status}}"],
            capture_output=True, text=True, timeout=30, encoding="utf-8", errors="ignore")
    except Exception as exc:  # noqa: BLE001
        return "⏭", f"演示栈        跳过（docker 不可用：{type(exc).__name__}）"
    rows = [ln.split("\t") for ln in (q.stdout or "").strip().splitlines() if ln.strip()]
    if not rows:
        return "⏭", "演示栈        未创建（demo/up.sh 可起）"
    running = [r for r in rows if len(r) > 1 and r[1] == "running"]
    unhealthy = [r for r in running if len(r) > 2 and "unhealthy" in r[2]]
    stopped = [r for r in rows if len(r) > 1 and r[1] != "running"]

    def one_shot_ok(row: list[str]) -> bool:
        """一次性容器（demo-seed）跑完 Exited (0) 是**正常状态**，不是挂了。

        如果把它算成失败，每天都会红一次，然后这个红就会被无视——
        真正挂了的时候也没人看。所以只把「非 0 退出」当失败。
        """
        status = row[2] if len(row) > 2 else ""
        return status.startswith("Exited (0)")

    bad_stopped = [r for r in stopped if not one_shot_ok(r)]
    if not stopped and not unhealthy:
        return "✅", f"演示栈        {len(running)}/{len(rows)} 容器运行中"
    if not running:
        return "⏭", f"演示栈        未启动（{len(rows)} 个容器已停）——演示前需 `ZebraDemo/demo/up.sh`"
    if unhealthy or bad_stopped:
        bad = unhealthy or bad_stopped
        names = ",".join(b[0] for b in bad[:5])
        return "❌", f"演示栈        部分异常（{len(running)}/{len(rows)} 运行）：{names}"
    done = ",".join(r[0] for r in stopped)
    return "✅", f"演示栈        {len(running)}/{len(rows)} 运行 + 一次性任务已结束（{done}）"


def run_live_verify() -> tuple[str, str]:
    """活环境验证：真写一次 → 回查 → 判定。

    返回 (状态, 一行摘要)。状态取 ✅ / ❌ / ⏭。
    没配口令时返回 ⏭ —— 不能因为缺凭据就让整轮自检变红，
    但也不能假装通过（那样等于把「没验」当「验过了」）。
    """
    if not os.environ.get("ADMIN_PASS"):
        return "⏭", "活环境验证    跳过（secrets.env 里没有 ADMIN_PASS）"
    py = sys.executable
    try:
        p = subprocess.run([py, LIVE_VERIFY, "--password", os.environ["ADMIN_PASS"]],
                           cwd=AGENT, capture_output=True, text=True,
                           encoding="utf-8", errors="ignore", timeout=180)
    except subprocess.TimeoutExpired:
        return "❌", "活环境验证    超时（>180s）"
    out = (p.stdout or "") + (p.stderr or "")
    if p.returncode == 0:
        passed = [ln for ln in out.splitlines() if ln.strip().startswith("✅") and "验证" in ln]
        return "✅", f"活环境验证    {len(passed)} 条规则 verified"
    tail = [ln for ln in out.splitlines() if ln.strip()][-2:]
    return "❌", "活环境验证    " + (" / ".join(t.strip()[:80] for t in tail) or "失败")


def run_reconcile() -> tuple[str, str]:
    """写操作对账：把「执行完但没补结果」的写操作按 verify 规则核对掉。

    为什么每天都要跑：这类行只会在进程被 kill / 网络断在写后那一刻产生，
    它不会自己消失，而且**看起来像「一切正常」**——账上多一条 inflight，
    只有对账才能把它收成 done 或 unknown。
    """
    if not os.environ.get("ADMIN_PASS"):
        return "⏭", "写操作对账    跳过（没有 ADMIN_PASS）"
    try:
        p = subprocess.run([sys.executable, "-m", "mcp_server.zebra_mcp.reconcile_cli",
                            "--password", os.environ["ADMIN_PASS"], "--minutes", "5"],
                           cwd=AGENT, capture_output=True, text=True,
                           encoding="utf-8", errors="ignore", timeout=240)
    except subprocess.TimeoutExpired:
        return "❌", "写操作对账    超时（>240s）"
    out = (p.stdout or "") + (p.stderr or "")
    if p.returncode == 0:
        line = next((ln for ln in out.splitlines() if ln.startswith("✅")), "✅ 无待对账的写操作")
        return "✅", "写操作对账    " + line.lstrip("✅ ").strip()[:80]
    unknown = [ln for ln in out.splitlines() if ln.strip().startswith("⚠️")]
    if unknown:
        return "❌", "写操作对账    有 " + str(len(unknown)) + " 条需要人工核对（reconcile_cli --dry-run 看详情）"
    # 没有 ⚠️ 却以非 0 退出 = 它根本没跑起来（连不上库/登录失败），
    # 这种情况以前被报成「有 0 条需要人工核对」，等于把故障说成"没事"。
    reason = next((ln.strip() for ln in reversed(out.splitlines()) if ln.strip()), "退出码 " + str(p.returncode))
    return "❌", "写操作对账    对账脚本没跑起来：" + reason[:90]


def main() -> int:
    load_secrets()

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

    # 活环境验证（真写一次 + 回查）：静态检查证明不了「规则在真实接口上成立」
    live_state, live_line = run_live_verify()
    if live_state == "❌":
        fails.append(live_line)
        total += 1
    elif live_state == "⏭":
        total += 1

    demo_state, demo_line = demo_stack_state()
    if demo_state == "❌":
        fails.append(demo_line)
        total += 1
    elif demo_state == "⏭":
        total += 1

    rec_state, rec_line = run_reconcile()
    if rec_state == "❌":
        fails.append(rec_line)
        total += 1
    elif rec_state == "⏭":
        total += 1

    if code == 0 and not fails:
        print(f"✅ ZebraOps 自检全绿（{ok_count}/{total} 项，{sec:.0f}s）")
        for ln in rows:
            print("   " + ln.split("  ")[0])
        print("   " + live_line)
        print("   " + demo_line)
        print("   " + rec_line)
        return 0

    # 有失败：结论 + 失败项 + 该项的最后几行
    print(f"❌ ZebraOps 自检有 {len(fails)} 项失败（{ok_count}/{total} 通过，{sec:.0f}s）")
    print("   " + live_line)
    print("   " + demo_line)
    print("   " + rec_line)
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
