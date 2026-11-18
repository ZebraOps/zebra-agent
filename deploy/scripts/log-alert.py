#!/usr/bin/env python3
"""网关 5xx 突增告警。

为什么需要：访问日志已经落库了，但只有人主动打开页面才看得见。
平台最需要告警的恰恰是「用户已经在报错、而没人知道」这半小时。

判定规则（都可调，写在文件顶部，不藏常量）：
  1. 窗口内 5xx >= MIN_5XX 且 5xx 占比 >= MIN_RATE  → 告警
  2. 或 5xx >= HARD_5XX（再多也比比例可靠：低流量时 1/3 = 33% 不代表出大事）
  3. 窗口内几乎没请求（< MIN_TOTAL）→ 不发告警，但打印 WARN：
     「没请求」和「没错误」是两件事，静默通过会让人误以为链路正常。

用法：
  python deploy/scripts/log-alert.py            # 打印结论，有告警才推飞书
  python deploy/scripts/log-alert.py --dry-run  # 只打印，不推送
退出码：0 = 正常 / 1 = 触发告警 / 2 = 检查失败（连不上网关等）
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import urllib.error
import urllib.request

GATEWAY = os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121")
SECRETS = pathlib.Path(os.environ.get("ZEBRA_SECRETS", "deploy/local/secrets.env"))
FEISHU = pathlib.Path(os.environ.get(
    "ZEBRA_FEISHU_SEND",
    r"C:/Users/chenwenming/AppData/Local/hermes/skills/software-development/feishu-media-send/scripts/feishu_send.py",
))
CHAT = os.environ.get("ZEBRA_ALERT_CHAT", "oc_545415fac4d65120ef5c562b5f801492")

# 阈值可用环境变量覆盖：既方便按环境调，也让「告警分支」能被真实触发测试，
# 而不是全凭相信 if 写对了
WINDOW_HOURS = int(os.environ.get("ZEBRA_ALERT_WINDOW_HOURS", "1"))
MIN_TOTAL = int(os.environ.get("ZEBRA_ALERT_MIN_TOTAL", "20"))
MIN_5XX = int(os.environ.get("ZEBRA_ALERT_MIN_5XX", "5"))
MIN_RATE = float(os.environ.get("ZEBRA_ALERT_MIN_RATE", "0.05"))
HARD_5XX = int(os.environ.get("ZEBRA_ALERT_HARD_5XX", "20"))


def load_secrets() -> dict[str, str]:
    out: dict[str, str] = {}
    if SECRETS.exists():
        for line in SECRETS.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("ADMIN_USER", "ADMIN_PASS"):
        if os.environ.get(k):
            out[k] = os.environ[k]
    return out


def http(method: str, path: str, token: str | None = None, body: dict | None = None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GATEWAY + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    # 定时任务用 --quiet：正常时输出空 → 不打扰；只有告警才有输出
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    sec = load_secrets()
    user, pwd = sec.get("ADMIN_USER", ""), sec.get("ADMIN_PASS", "")
    if not user or not pwd:
        print("❌ secrets.env 里没有 ADMIN_USER / ADMIN_PASS")
        return 2

    try:
        tok = http("POST", "/rbac/login/access-token", body={"username": user, "password": pwd})["data"]["token"]
        s = http("GET", f"/admin/logs/summary?hours={WINDOW_HOURS}", tok)["data"]
    except (urllib.error.URLError, KeyError, ValueError) as e:
        print(f"❌ 查询失败：{e}")
        return 2

    total = int(s.get("total") or 0)
    err5 = int(s.get("err_5xx") or 0)
    err4 = int(s.get("err_4xx") or 0)
    rate = (err5 / total) if total else 0.0

    if not args.quiet:
        print(f"窗口 {WINDOW_HOURS}h：请求 {total} / 4xx {err4} / 5xx {err5}（5xx 占比 {rate:.2%}）")

    if total < MIN_TOTAL:
        if not args.quiet:
            print(f"⚠️ 窗口内请求过少（{total} < {MIN_TOTAL}），不予判定——"
                  f"「没请求」不等于「没错误」，请确认网关是否在收流量")
        return 0

    alert = (err5 >= MIN_5XX and rate >= MIN_RATE) or err5 >= HARD_5XX
    if not alert:
        if not args.quiet:
            print("✅ 5xx 未超阈值")
        return 0

    # 拉几条具体 5xx，让告警能直接指向问题，而不是只给一个数字
    detail = ""
    try:
        rows = http("GET", f"/admin/logs?status_class=5xx&size=5", tok)["data"].get("records") or []
        for r in rows[:5]:
            detail += f"\n· {r.get('method')} {r.get('path')} → {r.get('status')}（{r.get('latency_ms')}ms）"
    except Exception:  # 细节拿不到也要把告警发出去
        detail = "\n· （明细拉取失败）"

    msg = (f"🚨 网关 5xx 突增\n窗口：最近 {WINDOW_HOURS} 小时\n"
           f"请求 {total} 条，5xx {err5} 条（{rate:.1%}），4xx {err4} 条{detail}\n"
           f"排查：平台治理 → 全局日志（筛 only_error）")
    print(msg)

    if args.dry_run:
        print("（--dry-run，未推送）")
        return 1
    if FEISHU.exists():
        r = subprocess.run([sys.executable, str(FEISHU), CHAT, "--text", msg],
                           capture_output=True, text=True, timeout=60)
        print("推送：", (r.stdout or r.stderr).strip()[:120])
    else:
        print("⚠️ 找不到飞书发送脚本，只在本地输出")
    return 1


if __name__ == "__main__":
    sys.exit(main())
