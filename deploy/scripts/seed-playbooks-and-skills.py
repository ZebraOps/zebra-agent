#!/usr/bin/env python3
"""一键导入 ZebraOps 开箱即用「20 条标准处置预案 + 排障 Skills」资产包（幂等可重跑）。

用法：
  python deploy/scripts/seed-playbooks-and-skills.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent_api.asset_pack import seed_standard_assets  # noqa: E402


def main() -> int:
    res = seed_standard_assets()
    print("=== ZebraOps 标准预案与排障技能资产包同步完成 ===")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
