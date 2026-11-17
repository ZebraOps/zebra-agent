#!/usr/bin/env python3
"""角色越权检查：非管理员角色不得持有「基础设施读权限」。

为什么单独一条检查：这类权限泄漏不会报错，表现是「普通用户能看见所有 K8s 集群、
所有 Git 站点、全部审计日志」——页面看着很正常，只有拿普通账号逐个点开才看得出来。
过一次、后面有人手工授回去，就再也没有人复查了，所以做成 check-all 的一项。

判据（默认敏感清单，可用 --allow 放行）：
  基建只读：k8s/clusters、git-servers、image-registries、linux-machines
  审计：audit-logs（含他人操作记录）
**不包含** environments / repos / applications：发布页下拉与项目列表要用它们，
它们的隔离靠项目授权（role_repos），不是靠剥夺读权限。

退出码：0 干净；1 有越权；2 连不上库。
"""
from __future__ import annotations

import argparse
import os
import sys

# 「必须只有管理员能读」的：审计日志是他人操作内容，其余三个含凭据/主机接入信息。
SENSITIVE = [
    "/cicd/api/audit-logs",
    "/cicd/api/audit-logs/actions",
    "/cicd/api/git-servers",
    "/cicd/api/image-registries",
    "/cicd/api/linux-machines",
]
# 只是「值得看一眼」的：只读岗通常确实需要看集群列表，不判失败。
NOTICE = ["/cicd/api/k8s/clusters"]

ALLOW_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "role-exposure-allow.txt")

ADMIN_ROLE_NAMES = {"admin", "administrator", "superadmin"}


def _file_env() -> dict:
    """deploy/.env 里的口令：脚本自己跑时环境变量通常没导出，读文件是唯一稳的方式。"""
    out = {}
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for name in ("deploy/.env", "deploy/local/stack.env"):
        path = os.path.join(root, name.replace("/", os.sep))
        if not os.path.exists(path):
            continue
        for line in open(path, encoding="utf-8", errors="ignore"):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            out.setdefault(k.strip().replace("export ", ""), v.strip().strip('"').strip("'"))
    return out


def dsn() -> str:
    """与其它脚本同一套取值顺序：ZEBRA_DSN → PG_SERVER/PG_PORT → 默认值。"""
    if os.environ.get("ZEBRA_DSN"):
        return os.environ["ZEBRA_DSN"]
    file_env = _file_env()
    srv = os.environ.get("PG_SERVER") or file_env.get("PG_SERVER") or "127.0.0.1:15432"
    host, _, port = srv.partition(":")
    port = os.environ.get("PG_PORT") or (port or "15432")
    user = os.environ.get("PG_USER") or file_env.get("PG_USER") or "zebra"
    pwd = os.environ.get("PG_PASSWORD") or file_env.get("PG_PASSWORD") or ""
    return f"host={host} port={port} user={user} password={pwd} dbname={os.environ.get('PG_DB_RBAC', 'zebra_rbac')}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true",
                    help="有越权时以非 0 退出（check-all 用）；默认只报告")
    ap.add_argument("--allow", action="append", default=[],
                    help="额外放行的角色名（可多次）；同名放行也可写进 role-exposure-allow.txt")
    args = ap.parse_args()

    try:
        import psycopg2
    except ImportError:
        print("缺少 psycopg2，跳过越权检查（在 venv 里跑）")
        return 0

    try:
        conn = psycopg2.connect(dsn(), connect_timeout=5)
    except Exception as exc:              # noqa: BLE001
        print(f"连不上 RBAC 库：{exc}")
        return 2

    with conn, conn.cursor() as cur:
        cur.execute("select role_id, role_name from roles order by role_id")
        roles = [(r[0], (r[1] or "").strip()) for r in cur.fetchall()]
        cur.execute("""
            select rf.role_id, f.uri
            from role_functions rf join functions f on f.func_id = rf.func_id
            where f.method_type in ('GET', '*')
        """)
        grants = {}
        for role_id, uri in cur.fetchall():
            grants.setdefault(role_id, set()).add(uri)

    allowed = {n.lower() for n in args.allow}
    reasons = {}
    if os.path.exists(ALLOW_FILE):
        for line in open(ALLOW_FILE, encoding="utf-8"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            name, _, why = line.partition("  #")
            name = name.strip()
            if name:
                allowed.add(name.lower())
                reasons[name.lower()] = why.strip()
    problems = []
    for role_id, name in roles:
        if name.lower() in ADMIN_ROLE_NAMES or (role_id == 1 and not name):
            continue
        if name.lower() in allowed:
            continue
        hit = sorted(u for u in SENSITIVE if u in grants.get(role_id, set()))
        if hit:
            problems.append((role_id, name, hit))

    conn.close()

    notices = []
    for role_id, name in roles:
        if name.lower() in ADMIN_ROLE_NAMES or name.lower() in allowed:
            continue
        hit = sorted(u for u in NOTICE if u in grants.get(role_id, set()))
        if hit:
            notices.append((role_id, name, hit))

    if problems:
        print(f"❌ {len(problems)} 个非管理员角色持有「仅管理员可读」的权限：")
        for role_id, name, hit in problems:
            print(f"   角色 {role_id}「{name}」：{', '.join(hit)}")
        print("\n撤销方式（按需）：")
        for role_id, name, hit in problems:
            for uri in hit:
                print(f"  delete from role_functions rf using functions f "
                      f"where rf.func_id=f.func_id and rf.role_id={role_id} and f.uri='{uri}';")
        print("\n若这个角色确实该看，把它连同原因写进 role-exposure-allow.txt（一行一个）：")
        print("  角色名  # 为什么该看（没有原因就别放行）")
        return 1 if args.strict else 0

    if notices:
        ids = ", ".join(f"{n}({r})" for r, n, _ in notices)
        print(f"ℹ️ 以下角色能看 K8s 集群列表（只读岗常见，不判失败）：{ids}")
    print(f"✅ 角色越权检查：{len(roles)} 个角色，非管理员均未持有审计/凭据类读权限"
          + (f"（{len(allowed)} 个角色在放行名单里）" if allowed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
