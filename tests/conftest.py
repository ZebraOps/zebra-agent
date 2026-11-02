"""测试公共夹具：从 deploy/.env 读连接串，不回显任何密钥。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_env() -> None:
    env_file = ROOT / "deploy" / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_env()
os.environ.setdefault("ZEBRA_DSN", (
    f"host={os.environ.get('PG_SERVER', '127.0.0.1')} "
    f"port={os.environ.get('PG_PORT', '5432')} "
    f"dbname={os.environ.get('PG_DB', 'zebra_cicd')} "
    f"user={os.environ.get('PG_USER', 'zebra')} "
    f"password={os.environ.get('PG_PASSWORD', '')}"
))

sys.path.insert(0, str(ROOT))
