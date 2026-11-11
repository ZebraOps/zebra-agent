#!/usr/bin/env python3
"""发布 → 回滚 端到端验证（唯一会真正动集群的 E2E，谨慎使用）。

它做的事：
  1. 用 preflight 确认「应用 × 环境」的发布配置齐全
  2. 发起一次真实发布，轮询到终态；失败即报错（带后端给的失败原因）
  3. 发布成功后，取上一个成功版本并发起回滚
  4. 轮询回滚任务，断言回到 SUCCESS

默认对象是本地演示应用（app=3 演示应用 / env=2 开发环境），因为它们配好了
构建模板 zerb-demo-build 和部署模板 todo-service-deploy，且不是生产环境。

用法：
  python deploy/scripts/e2e-publish.py                 # 用默认 app3/env2
  python deploy/scripts/e2e-publish.py --app 3 --env 2
  python deploy/scripts/e2e-publish.py --no-rollback   # 只发布不回滚
  python deploy/scripts/e2e-publish.py --dry-run       # 只做 preflight

退出码：0 全过；1 失败。
超时：单阶段默认 600 秒（Jenkins 构建慢时确实要几分钟）。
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
    req = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()[:300]
        raise SystemExit(f"{method} {path} → HTTP {e.code}: {raw}")


def poll(task_id, token, timeout):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        d = http("GET", f"/cicd/api/deploys/{task_id}", token=token).get("data") or {}
        st = d.get("status")
        if st != last:
            print(f"   #{task_id} {st}  {d.get('message') or ''}"[:160])
            last = st
        if st in TERMINAL:
            return d, time.time() - t0
        time.sleep(5)
    raise SystemExit(f"任务 #{task_id} 超时未结束（>{timeout}s），最后状态 {last}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", type=int, default=3)
    ap.add_argument("--env", type=int, default=2)
    ap.add_argument("--ref", default="main")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--no-rollback", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    tok = http("POST", "/rbac/login/access-token", {"username": USER, "password": PW})["data"]["token"]

    print(f"[1/4] 发布前置检查 app={args.app} env={args.env}")
    pf = http("GET", f"/cicd/api/deploys/preflight?application_id={args.app}&env_id={args.env}", token=tok).get("data") or {}
    if not pf.get("ready"):
        raise SystemExit(f"配置不全，无法发布：{json.dumps(pf, ensure_ascii=False)[:300]}")
    print(f"   {pf.get('application_name')} → {pf.get('env_name')}（构建 {pf.get('jenkins_job_name')}）")
    if args.dry_run:
        print("dry-run：只做前置检查")
        return 0

    print("[2/4] 发起发布")
    created = http("POST", "/cicd/api/deploys",
                   # 后端要 project_id（应用 id）而不是 application_id
                   {"project_id": args.app, "env_id": args.env, "git_ref": args.ref}, tok)
    task_id = (created.get("data") or {}).get("task_id")
    if not task_id:
        raise SystemExit(f"创建任务失败：{created}")
    print(f"   任务 #{task_id}")
    d, sec = poll(task_id, tok, args.timeout)
    if d.get("status") != "SUCCESS":
        raise SystemExit(f"发布失败（{sec:.0f}s）：{d.get('message')}")
    print(f"   ✅ 发布成功，用时 {sec:.0f}s")

    # 记录本次版本，供回滚参照
    ver = d.get("image_tag") or d.get("git_ref") or ""
    print(f"   版本：{ver}")

    if args.no_rollback:
        print("[3/4] 跳过回滚（--no-rollback）")
        return 0

    print("[3/4] 查上一个成功版本")
    prev = http("GET", f"/cicd/api/deploys/{task_id}/previous-success", token=tok).get("data")
    if not prev:
        print("   ⚠️ 没有上一个成功版本（首次发布），跳过回滚验证")
        return 0
    prev_tag = prev.get("image_tag") or prev.get("git_ref")
    print(f"   上一个成功版本：{prev_tag}（任务 #{prev.get('id')}）")

    print("[4/4] 发起回滚")
    # 后端语义：POST /deploys/{当前任务}/rollback?target=previous
    # 会自己找「更早的成功版本」并建回滚任务，body 不需要传任何东西。
    rb = http("POST", f"/cicd/api/deploys/{task_id}/rollback?target=previous", None, tok)
    rb_data = rb.get("data") or {}
    rb_id = rb_data.get("id") or rb_data.get("task_id")
    if not rb_id:
        raise SystemExit(f"回滚创建失败：{rb}")
    print(f"   回滚任务 #{rb_id}（回到 {rb_data.get('image_tag')}）")
    d2, sec2 = poll(rb_id, tok, args.timeout)
    if d2.get("status") != "SUCCESS":
        raise SystemExit(f"回滚失败（{sec2:.0f}s）：{d2.get('message')}")
    print(f"   ✅ 回滚成功，用时 {sec2:.0f}s，当前版本 {d2.get('image_tag') or d2.get('git_ref')}")

    print()
    print("✅ 发布 → 回滚 全链路通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
