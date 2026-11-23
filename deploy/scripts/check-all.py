#!/usr/bin/env python3
"""一条命令跑完所有自检（静态一致性 + 权限矩阵 + 单元测试）。

为什么要有：现在校验散在四五个脚本里，靠人记得跑，等于没有。
改完代码跑 `python deploy/scripts/check-all.py`，几十秒内给一张结论表。

用法：
  python deploy/scripts/check-all.py            # 全量（含单元测试，较慢）
  python deploy/scripts/check-all.py --fast     # 跳过 go test / pytest / 界面 E2E
  python deploy/scripts/check-all.py --ui       # 额外跑权限界面断言（需栈在跑）

退出码：0 全绿；1 有失败项。
"""
import argparse
import os
import subprocess
import sys
import time

AGENT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CICD = os.path.join(os.path.dirname(AGENT), "zebraops", "ZebraCICD")
GATEWAY = os.path.join(os.path.dirname(AGENT), "zebraops", "ZebraGateway")
RBAC = os.path.join(os.path.dirname(AGENT), "zebraops", "ZebraRBAC")
ADMIN = os.path.join(os.path.dirname(AGENT), "zebraops", "ZebraAdmin")
PY = sys.executable


def run(name, cmd, cwd=None, timeout=600, env=None):
    t0 = time.time()
    e = os.environ.copy()
    # Gateway 的 config 测试断言「未配置字段应为空」，但本机环境里导出了
    # ZEBRA_GW_* / ZEBRA_APP_*（本地栈启动脚本留下的），会把默认值覆盖掉。
    # 跑测试前统一摘掉这些变量，否则每次都是假失败。
    for k in list(e):
        if k.startswith("ZEBRA_"):
            e.pop(k, None)
    if env:
        e.update(env)
    try:
        p = subprocess.run(cmd, cwd=cwd, timeout=timeout, capture_output=True, text=True,
                           encoding="utf-8", errors="ignore", env=e, shell=isinstance(cmd, str))
        ok = p.returncode == 0
        out = ((p.stdout or "") + (p.stderr or "")).strip()
    except subprocess.TimeoutExpired:
        ok, out = False, f"超时（{timeout}s）"
    except Exception as ex:  # noqa: BLE001
        ok, out = False, str(ex)[:200]
    tail = "\n".join([ln for ln in out.splitlines() if ln.strip()][-4:])
    return {"name": name, "ok": ok, "sec": round(time.time() - t0, 1), "tail": tail}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true", help="跳过单元测试与界面断言")
    ap.add_argument("--ui", action="store_true", help="额外跑权限界面断言")
    ap.add_argument("--e2e", action="store_true", help="额外跑三条只读关键路径 E2E")
    ap.add_argument("--publish", action="store_true", help="额外跑「发布→回滚」（会真的部署到开发环境，约 1 分钟）")
    ap.add_argument("--publish-fail", action="store_true", help="额外跑「构建失败 / 健康检查失败」（会临时改应用配置，自动还原）")
    args = ap.parse_args()

    checks = []

    # 1. 系统地图与代码一致
    checks.append(run("系统地图一致性", [PY, "deploy/scripts/gen-system-map.py", "--check"], cwd=AGENT, timeout=180))

    # 2. 组件清单：hasComp 用了必须登记
    checks.append(run("组件清单登记", [PY, "scripts/check-components.py"], cwd=ADMIN, timeout=120))

    # 3. antd 间距
    checks.append(run("antd 间距", [PY, "scripts/check-antd-spacing.py", "--strict"], cwd=ADMIN, timeout=120))
    # 控件高度只能由 token 决定：CSS 里再钉一条，按钮和输入框必然差几个像素
    # （2026-11-18 文档管理页「搜索框 38 / 搜索按钮 34」就是这么来的）
    checks.append(run("控件高度", [PY, "scripts/check-control-height.py", "--strict"], cwd=ADMIN, timeout=60))

    # 边缘路由覆盖：公网入口 nginx 漏一个前缀，页面就「能打开但没数据」（2026-11-23 /alert 事故）
    checks.append(run("边缘路由覆盖", [PY, "deploy/scripts/check-edge-routes.py"], cwd=AGENT, timeout=60))

    # 4. 前端类型检查
    npx = "npx.cmd" if os.name == "nt" else "npx"
    checks.append(run("前端 tsc", [npx, "tsc", "-b", "--pretty", "false"], cwd=ADMIN, timeout=600))

    # 5. 平台配置项一致性：库里有行但没人读 / 代码读了但库里没行，两种都不报错只让人困惑
    checks.append(run("配置项一致性", [PY, "deploy/scripts/check-settings-keys.py"], cwd=AGENT, timeout=120))

    # 5. 表格用法：ProTable 必须走 @/components/ZProTable，antd Table 必须显式写 scroll
    checks.append(run("表格用法", [PY, "scripts/check-table-usage.py"], cwd=ADMIN, timeout=120))

    # 6. 角色越权：非管理员不得持有审计/凭据类读权限（放行名单在 scripts/role-exposure-allow.txt）
    checks.append(run("角色越权", [PY, "deploy/scripts/check-role-exposure.py", "--strict"], cwd=AGENT, timeout=120))

    # 7. 权限矩阵（接口层，不打界面）
    checks.append(run("权限矩阵", [PY, "deploy/scripts/verify-perm-all.py", "--no-ui"], cwd=AGENT, timeout=600))

    # 验证器自身的反向自检：证明每种断言「能红」。
    # 不做这一步的话，一条恒真的断言和一条好断言在报告里看起来一模一样。
    checks.append(run("验证器反向自检", [PY, "deploy/scripts/verify-selfcheck-negative.py"], cwd=AGENT, timeout=120))

    if not args.fast:
        checks.append(run("CICD 单测", ["go", "test", "./internal/...", "-count=1"], cwd=CICD, timeout=900))
        checks.append(run("Gateway 单测", ["go", "test", "./...", "-count=1"], cwd=GATEWAY, timeout=900))

    if args.ui:
        checks.append(run("权限界面断言", [PY, "deploy/scripts/verify-perm-all.py"], cwd=AGENT, timeout=900))

    if args.e2e:
        checks.append(run("关键路径 E2E", [PY, "deploy/scripts/e2e-smoke.py"], cwd=AGENT, timeout=900))
        # 页面体检：数值显示坏了（NaN）、表格被裁又没有滚动条，这些只看「元素存在」是发现不了的
        checks.append(run("页面体检 E2E", [PY, "deploy/scripts/page-audit.py"], cwd=AGENT, timeout=900))

    if args.publish:
        # 有副作用：会真的构建 + 部署到开发环境，并回滚一次
        checks.append(run("发布→回滚 E2E", [PY, "deploy/scripts/e2e-publish.py"], cwd=AGENT, timeout=1200))

    if args.publish_fail:
        checks.append(run("发布失败路径 E2E", [PY, "deploy/scripts/e2e-publish-fail.py"], cwd=AGENT, timeout=1800))

    print()
    width = max(len(c["name"]) for c in checks) + 2
    for c in checks:
        mark = "✅" if c["ok"] else "❌"
        print(f"{mark} {c['name']:<{width}}{c['sec']:>6.1f}s")
        if not c["ok"] and c["tail"]:
            for ln in c["tail"].splitlines():
                print(f"     {ln[:150]}")

    bad = [c for c in checks if not c["ok"]]
    print()
    if bad:
        print(f"❌ {len(bad)}/{len(checks)} 项失败：{', '.join(c['name'] for c in bad)}")
        return 1
    print(f"✅ {len(checks)} 项全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
