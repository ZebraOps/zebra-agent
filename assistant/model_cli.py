"""模型配置管理：增删查、启停、设默认。

命令行：
  python -m assistant.model_cli add --provider deepseek --model deepseek-chat \
      --base-url https://api.deepseek.com/v1 --key sk-xxx --cost-in 0.001 --cost-out 0.002
  python -m assistant.model_cli list
  python -m assistant.model_cli enable 3 / disable 3 / set-default 3
"""
from __future__ import annotations

import argparse
import os
from decimal import Decimal

import psycopg2
import psycopg2.extras

from assistant import crypto
from assistant.modelgw import ModelConfig


def _dsn() -> str:
    dsn = os.environ.get("ZEBRA_DSN")
    if dsn:
        return dsn
    env_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy", ".env")
    vals: dict[str, str] = {}
    if os.path.exists(env_file):
        with open(env_file, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    vals[k.strip()] = v.strip()
    # 环境变量优先：start-all.ps1 从 stack.env 导入 PG_SERVER=host:port（PG 宿主端口会变，
    # 5432 曾被 Windows 保留端口段占用，改成了 15432）。只读 deploy/.env 的话，
    # 端口一改、库一迁，这里就静默连回 5432 —— 表现为「小马对话点了没反应」，日志里是 connection refused。
    host = os.environ.get("PG_SERVER") or vals.get("PG_SERVER") or "127.0.0.1"
    port = os.environ.get("PG_PORT") or vals.get("PG_PORT") or ""
    if ":" in host:
        host, _, embedded = host.rpartition(":")
        if not port:
            port = embedded
    port = port or "5432"
    db = os.environ.get("PG_DB") or vals.get("PG_DB", "zebra_cicd")
    user = os.environ.get("PG_USER") or vals.get("PG_USER", "zebra")
    pwd = os.environ.get("PG_PASSWORD") or vals.get("PG_PASSWORD", "")
    return f"host={host} port={port} dbname={db} user={user} password={pwd}"


def _conn():
    return psycopg2.connect(_dsn())


def add(provider: str, model: str, base_url: str, key: str | None,
        cost_in: float = 0.0, cost_out: float = 0.0, max_tokens: int = 2048,
        cost_cache_in: float = 0.0, peak_pricing: bool = False) -> int:
    cipher = crypto.encrypt(key) if key else None
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_model (provider, model, base_url, key_cipher, cost_in, cost_out, max_tokens,
                                         cost_cache_in, peak_pricing)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (provider, model) DO UPDATE
                 SET base_url=EXCLUDED.base_url, key_cipher=EXCLUDED.key_cipher,
                     cost_in=EXCLUDED.cost_in, cost_out=EXCLUDED.cost_out, max_tokens=EXCLUDED.max_tokens,
                     cost_cache_in=EXCLUDED.cost_cache_in, peak_pricing=EXCLUDED.peak_pricing
               RETURNING id""",
            (provider, model, base_url, cipher, Decimal(str(cost_in)), Decimal(str(cost_out)), max_tokens,
             Decimal(str(cost_cache_in)), peak_pricing),
        )
        return int(cur.fetchone()[0])


def list_models(only_enabled: bool = False) -> list[dict]:
    sql = ("SELECT id, provider, model, base_url, key_cipher, cost_in, cost_out, cost_cache_in,"
           " max_tokens, enabled, is_default, peak_pricing FROM agent_model")
    if only_enabled:
        sql += " WHERE enabled"
    sql += " ORDER BY id"
    with _conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql)
        rows = [dict(r) for r in cur.fetchall()]
    for r in rows:
        cipher = r.pop("key_cipher")
        r["key_masked"] = crypto.mask(crypto.decrypt(cipher)) if cipher else ""
        r["cost_in"] = float(r["cost_in"])
        r["cost_out"] = float(r["cost_out"])
        r["cost_cache_in"] = float(r["cost_cache_in"])
    return rows


def set_default(model_id: int) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE agent_model SET is_default = false WHERE is_default")
        cur.execute("UPDATE agent_model SET is_default = true, enabled = true WHERE id = %s", (model_id,))


def set_enabled(model_id: int, enabled: bool) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE agent_model SET enabled = %s WHERE id = %s", (enabled, model_id))
        if not enabled:
            cur.execute("UPDATE agent_model SET is_default = false WHERE id = %s", (model_id,))


def default_config() -> ModelConfig:
    with _conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("""SELECT * FROM agent_model WHERE enabled
                       ORDER BY is_default DESC, id LIMIT 1""")
        row = cur.fetchone()
    if not row:
        raise RuntimeError("没有可用的模型配置，请先 add 一个并 set-default")
    key = crypto.decrypt(row["key_cipher"]) if row["key_cipher"] else None
    return ModelConfig(row["provider"], row["model"], row["base_url"], key,
                       float(row["cost_in"]), float(row["cost_out"]), row["max_tokens"],
                       cost_cache_in=float(row["cost_cache_in"]),
                       peak_pricing=bool(row["peak_pricing"]))


def config_for(model_id: int) -> ModelConfig:
    with _conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("SELECT * FROM agent_model WHERE id = %s", (model_id,))
        row = cur.fetchone()
    if not row:
        raise RuntimeError(f"模型 {model_id} 不存在")
    key = crypto.decrypt(row["key_cipher"]) if row["key_cipher"] else None
    return ModelConfig(row["provider"], row["model"], row["base_url"], key,
                       float(row["cost_in"]), float(row["cost_out"]), row["max_tokens"],
                       cost_cache_in=float(row["cost_cache_in"]),
                       peak_pricing=bool(row["peak_pricing"]))


def main() -> None:
    ap = argparse.ArgumentParser(description="小马模型配置")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add")
    a.add_argument("--provider", required=True)
    a.add_argument("--model", required=True)
    a.add_argument("--base-url", required=True)
    a.add_argument("--key", default=None)
    a.add_argument("--cost-in", type=float, default=0.0)
    a.add_argument("--cost-out", type=float, default=0.0)
    a.add_argument("--max-tokens", type=int, default=2048)
    a.add_argument("--cost-cache-in", type=float, default=0.0)
    a.add_argument("--peak-pricing", action="store_true")

    sub.add_parser("list")
    for name in ("enable", "disable", "set-default"):
        p = sub.add_parser(name)
        p.add_argument("id", type=int)

    args = ap.parse_args()
    if args.cmd == "add":
        mid = add(args.provider, args.model, args.base_url, args.key,
                  args.cost_in, args.cost_out, args.max_tokens,
                  args.cost_cache_in, args.peak_pricing)
        print(f"已保存模型 id={mid}")
    elif args.cmd == "list":
        for r in list_models():
            flag = "★" if r["is_default"] else (" " if r["enabled"] else "×")
            print(f"{flag} {r['id']:>3} {r['provider']:<10} {r['model']:<24} {r['base_url']:<40} {r['key_masked']}")
    elif args.cmd == "set-default":
        set_default(args.id)
        print(f"默认模型已设为 {args.id}")
    else:
        set_enabled(args.id, args.cmd == "enable")
        print(f"模型 {args.id} 已{'启用' if args.cmd == 'enable' else '停用'}")


if __name__ == "__main__":
    main()
