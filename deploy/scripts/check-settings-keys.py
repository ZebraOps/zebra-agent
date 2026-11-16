"""校验「库里有配置项 ↔ 代码里真的有人读」双向一致。

为什么需要它：`platform_config` 是数据，映射是代码。加了行没人读（用户改了没反应），
或者代码读了库里没有的行（静默用默认值）——这两种都不会报错，只会让人觉得「配置中心是假的」。
这个脚本把两个方向都查出来，接进 check-all 就能在提交前挡住。

用法：
    python deploy/scripts/check-settings-keys.py          # 有未映射的项就非 0 退出
    python deploy/scripts/check-settings-keys.py -v       # 打印每个 key 被谁读
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CICD = ROOT.parent / "zebraops" / "ZebraCICD"
RAG = ROOT.parent / "zebraops" / "ZebraRAG"
RBAC = ROOT.parent / "zebraops" / "ZebraRBAC"

# 每个服务扫哪些位置（不是只看映射表：RBAC/CICD 的 key 是散在调用点的字符串字面量）
SOURCES: dict[str, list[Path]] = {
    "ZebraRAG": [RAG / "app"],
    "ZebraRBAC": [RBAC / "app"],
    "ZebraCICD": [CICD / "internal", CICD / "main.go"],
    # 小马（助手）直接读共用 key，走 SQL 明文 key，没有映射表
    "ZebraAgent": [ROOT / "assistant", ROOT / "agent_api"],
}

SCAN_EXT = {".py", ".go"}

# 已知「建了行但还没接线」的项：打印告警但不判失败，避免 check-all 长期红着被人忽略。
# 真正接线后从这份清单里删掉即可（脚本会开始校验它）。
KNOWN_UNCONNECTED = {
    "feature.agent.write_enabled",           # 小马写路径开关，P2
    "feature.deploy.auto_rollback_default",  # 新建部署默认值，P2
}

KEY_RE = re.compile(r"""["']((?:rag|rbac|cicd|feature)\.[a-z0-9_.]+)["']""")


def platform_keys() -> list[str]:
    """从库里读全部 key；库不可用则从建表 SQL 里读 INSERT 的 key（CI 里也能跑）。"""
    sql = (ROOT / "db" / "settings_schema.sql").read_text(encoding="utf-8")
    from_sql = sorted(set(KEY_RE.findall(sql)))
    dsn = os.environ.get("ZEBRA_SETTINGS_DSN")
    if dsn:
        import psycopg2
        with psycopg2.connect(dsn, connect_timeout=5) as conn, conn.cursor() as cur:
            cur.execute("SELECT key FROM platform_config ORDER BY key")
            db_keys = [r[0] for r in cur.fetchall()]
        if db_keys:
            return db_keys
    return from_sql


def consumers() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for service, paths in SOURCES.items():
        files: list[Path] = []
        for p in paths:
            if p.is_dir():
                files.extend(f for f in p.rglob("*") if f.suffix in SCAN_EXT)
            elif p.exists():
                files.append(p)
        if not files:
            print(f"  ! {service}：扫描位置不存在 {paths}")
            continue
        found: set[str] = set()
        for f in files:
            found.update(KEY_RE.findall(f.read_text(encoding="utf-8", errors="ignore")))
        for key in found:
            out.setdefault(key, []).append(service)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    keys = platform_keys()
    used = consumers()
    orphan = [k for k in keys if k not in used and k not in KNOWN_UNCONNECTED]  # 库里有、没人读
    known = [k for k in keys if k in KNOWN_UNCONNECTED]
    missing = [k for k in used if k not in keys]          # 代码读、库里没有

    if args.verbose:
        for k in keys:
            print(f"  {k:38} ← {', '.join(used.get(k, [])) or '（无人读取）'}")

    if known:
        print(f"⚠ {len(known)} 项已建行但尚未接线（页面已标注「P2 未接入」）：{', '.join(known)}")
    if orphan:
        print(f"✗ {len(orphan)} 个配置项在库里但没有任何服务读取（改了不会有反应）：")
        for k in orphan:
            print(f"    {k}")
    if missing:
        print(f"✗ {len(missing)} 个 key 被代码读取但库里没有对应行（会静默用默认值）：")
        for k in missing:
            print(f"    {k}  ← {', '.join(used[k])}")

    if orphan or missing:
        return 1
    print(f"✅ 配置项一致性：{len(keys)} 项，均有读取方")
    return 0


if __name__ == "__main__":
    sys.exit(main())
