#!/usr/bin/env python3
"""发布失败路径验证：失败要被正确识别、消息要能看懂、配置要能还原。

两条失败：
  A. 构建失败   —— 用一个不存在的分支发布，Jenkins 必然失败
  B. 健康检查失败 —— 临时把应用的健康检查 URL 改成不存在的路径，发布后健康检查不过

B 会改应用配置，脚本在 finally 里一定还原（即使中途报错）。
默认对象：app=3 演示应用 / env=2 开发环境。

用法：
  python deploy/scripts/e2e-publish-fail.py
  python deploy/scripts/e2e-publish-fail.py --only A|B
  python deploy/scripts/e2e-publish-fail.py --timeout 600

退出码：0 两条都按预期失败；1 有不符合预期的地方。
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:4120")
USER = os.environ.get("ADMIN_USER", "admin")
PW = os.environ.get("ADMIN_PASS", "admin")
TERMINAL = {"SUCCESS", "FAILED", "CANCELLED"}


def http(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
        h["X-User-Name"] = USER
    try:
        with urllib.request.urlopen(urllib.request.Request(BASE + path, data=data, headers=h, method=method), timeout=60) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path} → HTTP {e.code}: {e.read().decode()[:250]}")


def poll(task_id, token, timeout):
    t0, last = time.time(), None
    while time.time() - t0 < timeout:
        d = http("GET", f"/cicd/api/deploys/{task_id}", token=token).get("data") or {}
        st = d.get("status")
        if st != last:
            print(f"   #{task_id} {st}  {(d.get('message') or '')[:100]}")
            last = st
        if st in TERMINAL:
            return d, time.time() - t0
        time.sleep(5)
    raise SystemExit(f"任务 #{task_id} 超时（>{timeout}s），最后状态 {last}")


def deploy(token, app, env, ref, timeout):
    r = http("POST", "/cicd/api/deploys", {"project_id": app, "env_id": env, "git_ref": ref}, token)
    tid = (r.get("data") or {}).get("task_id")
    if not tid:
        raise SystemExit(f"创建任务失败：{r}")
    print(f"   任务 #{tid}（ref={ref}）")
    return poll(tid, token, timeout)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", type=int, default=3)
    ap.add_argument("--env", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--only", choices=["A", "B"], help="只跑其中一条")
    args = ap.parse_args()

    tok = http("POST", "/rbac/login/access-token", {"username": USER, "password": PW})["data"]["token"]
    fails = []

    # ── A. 构建失败 ─────────────────────────────────────────────
    if args.only in (None, "A"):
        print("[A] 构建失败：用一个不存在的分支")
        d, sec = deploy(tok, args.app, args.env, "no-such-branch-qa-20260101", args.timeout)
        msg = d.get("message") or ""
        if d.get("status") != "FAILED":
            fails.append(f"[A] 期望 FAILED，实际 {d.get('status')}：{msg[:120]}")
        elif not any(k in msg for k in ("构建", "Jenkins", "失败", "ERROR")):
            fails.append(f"[A] 失败消息看不出是构建问题：{msg[:120]}")
        else:
            print(f"   ✅ 按预期失败（{sec:.0f}s）：{msg[:100]}")

    # ── B. 健康检查失败 ────────────────────────────────────────
    if args.only in (None, "B"):
        print("[B] 健康检查失败：临时把健康检查 URL 指向不存在的路径")
        app = http("GET", f"/cicd/api/applications/{args.app}", token=tok).get("data") or {}
        backup = {k: app.get(k) for k in
                  ("health_check_type", "health_check_url", "health_check_expected_status",
                   "health_check_body_contains", "health_check_headers")}
        print(f"   原配置：type={backup['health_check_type']} url={backup['health_check_url']}")
        try:
            payload = dict(app)
            # 不能靠「换个不存在的路径」制造失败：演示应用对任何路径都回 200（catch-all），
            # 那样健康检查照样通过。改成「期望一个不可能出现的状态码」才稳定失败。
            payload.update({
                "health_check_type": "http",
                "health_check_url": backup.get("health_check_url") or "/health",
                "health_check_expected_status": "599",
            })
            http("PUT", f"/cicd/api/applications/{args.app}", payload, tok)
            d, sec = deploy(tok, args.app, args.env, "main", args.timeout)
            msg = d.get("message") or ""
            if d.get("status") != "FAILED":
                fails.append(f"[B] 期望 FAILED，实际 {d.get('status')}：{msg[:120]}")
            elif "健康检查" not in msg and "health" not in msg.lower():
                fails.append(f"[B] 失败消息没提健康检查：{msg[:120]}")
            else:
                print(f"   ✅ 按预期失败（{sec:.0f}s）：{msg[:100]}")
        finally:
            # 一定要还原，否则后续正常发布会一直失败
            payload = dict(app)
            payload.update({k: v for k, v in backup.items() if v is not None})
            http("PUT", f"/cicd/api/applications/{args.app}", payload, tok)
            chk = http("GET", f"/cicd/api/applications/{args.app}", token=tok).get("data") or {}
            print(f"   已还原：url={chk.get('health_check_url')}")

    print()
    if fails:
        print(f"❌ {len(fails)} 处不符合预期：")
        for f in fails:
            print("   " + f)
        return 1
    print("✅ 失败路径符合预期（失败被识别、消息可读、配置已还原）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
