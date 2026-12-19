"""测试公共夹具：从 deploy/.env 读连接串，不回显任何密钥。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_env() -> None:
    for env_file in (
        ROOT / "deploy" / "local" / "stack.env",
        ROOT / "deploy" / "local" / "secrets.env",
        ROOT / "deploy" / ".env",
    ):
        if not env_file.exists():
            continue
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            k, v = line.split("=", 1)
            val = v.strip().strip('"').strip("'")
            if val.startswith("$") and val[1:] in os.environ:
                val = os.environ[val[1:]]
            os.environ.setdefault(k.strip(), val)


_load_env()
# PG_SERVER 有两种写法：ZebraRBAC/Go 服务用 host:port，这里要拆开。
# 不兼容的话 shell 里 export 过 PG_SERVER=127.0.0.1:5432 就会让整包测试报
# "could not translate host name"，看起来像代码坏了。
_srv = os.environ.get("PG_SERVER", "127.0.0.1")
_pg_host, _, _pg_port = _srv.partition(":")
_pg_host = _pg_host or "127.0.0.1"
_pg_port = os.environ.get("PG_PORT") or (_pg_port or "5432")

os.environ.setdefault("ZEBRA_DSN", (
    f"host={_pg_host} "
    f"port={_pg_port} "
    f"dbname={os.environ.get('PG_DB', 'zebra_cicd')} "
    f"user={os.environ.get('PG_USER', 'zebra')} "
    f"password={os.environ.get('PG_PASSWORD', '')}"
))

sys.path.insert(0, str(ROOT))


import pytest  # noqa: E402


@pytest.fixture(scope="session")
def admin_token() -> str:
    """登录 admin 拿一个真 JWT，供需要网关的测试用（不打印）。"""
    import json
    import urllib.request
    user = os.environ.get("ADMIN_USER") or "admin"
    pw = os.environ.get("ADMIN_PASS") or os.environ.get("ZEBRA_ADMIN_PASSWORD") or "admin"
    req = urllib.request.Request(
        "http://127.0.0.1:4121/rbac/login/access-token",
        data=json.dumps({"username": user, "password": pw}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)["data"]["token"]
