#!/usr/bin/env python3
"""按依赖顺序把 ZebraAgent 的 SQL 建到库里（幂等，可重复跑）。

## 为什么需要「排序」而不是简单 sort

`db/*.sql` 是一堆增量脚本，彼此有依赖：

```
approval_schema.sql    需要 agent_tool_call        ← 由 audit_schema.sql 建
approval_session.sql   需要 agent_trace            ← 由 audit_schema.sql 建
assistant_cost.sql     需要 agent_model            ← 由 assistant_schema.sql 建
write_atomic.sql       需要 approval_id 列          ← 由 approval_schema.sql 加
```

按文件名字母序跑，前三个必然报 `relation does not exist` —— 而报错信息看起来像
「表结构不对」，实际只是顺序不对。所以这里显式分三层：

1. 基座：audit_schema / assistant_schema / settings_schema（被别的脚本引用）
2. 业务对象：incident / capability / memory / skill / mcp_server / approval
3. 收尾：各业务表的增量列（write_atomic / rollback_* / *_soft_delete / *_history）

## 用法

```bash
python deploy/scripts/init-db.py --dsn "host=127.0.0.1 port=15432 user=zebra password=… dbname=zebra_agent_test"
python deploy/scripts/init-db.py --check --dsn …   # 只检查关键表在不在，不建
```

CI 里由 .gitlab-ci.yml 调；本地也可以用它快速造一个干净的测试库。
"""
from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
DB = os.path.join(ROOT, "db")

# 顺序即依赖。没列出来的文件按名字排在最后一层（新加的增量脚本通常只依赖已有的表）
LAYERS = [
    # 1) 基座：被后面所有脚本引用的表
    ["audit_schema.sql", "assistant_schema.sql", "settings_schema.sql"],
    # 2) 审批与 MCP：incident_schema 里有外键指向 agent_approval，必须排在它前面
    ["approval_schema.sql", "approval_session.sql", "mcp_server.sql",
     "capability_schema.sql", "capability_zh.sql", "memory.sql", "skill_body.sql"],
    # 3) 依赖上面两层的业务表与增量列
    ["incident_schema.sql", "incident_search_index.sql", "assistant_cost.sql",
     "mcp_server_write.sql", "skill_history.sql", "skill_use.sql",
     "write_atomic.sql", "rollback_cols.sql", "rollback_status.sql",
     "memory_soft_delete.sql"],
]

# --check 只验证这些（其余表是可选功能，缺了不影响测试主链路）
KEY_TABLES = [
    "platform_config", "agent_tool", "agent_model", "agent_llm_call",
    "agent_session", "agent_message", "agent_tool_call", "agent_trace",
    "agent_approval", "agent_incident", "agent_incident_event",
]


def ordered_files() -> list[str]:
    seen, out = set(), []
    for layer in LAYERS:
        for name in layer:
            path = os.path.join(DB, name)
            if os.path.exists(path) and name not in seen:
                out.append(path)
                seen.add(name)
    for name in sorted(os.listdir(DB)):
        if name.endswith(".sql") and name not in seen:
            out.append(os.path.join(DB, name))
            seen.add(name)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", default=os.environ.get("ZEBRA_DSN", ""), help="psycopg2 DSN")
    ap.add_argument("--check", action="store_true", help="只检查关键表")
    args = ap.parse_args()
    if not args.dsn:
        print("需要 --dsn 或环境变量 ZEBRA_DSN")
        return 2

    try:
        import psycopg2
    except ImportError:
        print("缺少 psycopg2")
        return 2

    conn = psycopg2.connect(args.dsn)
    conn.autocommit = True
    cur = conn.cursor()

    if args.check:
        cur.execute("select table_name from information_schema.tables where table_schema='public'")
        have = {r[0] for r in cur.fetchall()}
        missing = [t for t in KEY_TABLES if t not in have]
        print(f"库内表数：{len(have)}")
        if missing:
            print(f"❌ 缺表：{', '.join(missing)}")
            return 1
        print(f"✅ 关键表齐全（{len(KEY_TABLES)} 个）")
        return 0

    failed = []
    for path in ordered_files():
        name = os.path.basename(path)
        try:
            with open(path, encoding="utf-8") as fh:
                cur.execute(fh.read())
            print(f"  ✅ {name}")
        except Exception as exc:                     # noqa: BLE001
            # 增量脚本重复执行时报「已存在」是正常的；其它错误要显式报出来
            msg = str(exc).strip().splitlines()[0]
            if "already exists" in msg or "duplicate" in msg:
                print(f"  ↺ {name}（已存在，跳过）")
            else:
                print(f"  ❌ {name}: {msg}")
                failed.append((name, msg))
    cur.close()
    conn.close()

    if failed:
        print(f"\n❌ {len(failed)} 个脚本失败")
        return 1
    print("\n✅ 建库完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
