#!/usr/bin/env bash
# 本地起 ZebraRBAC / ZebraRAG（Python，本机 venv 直跑）
# 用法：bash deploy/local/run-python.sh rbac|rag|all
set -euo pipefail

ROOT=${ZEBRAOPS_ROOT:-F:/code/zebraops}
AGENT=${ZEBRAAGENT_ROOT:-F:/code/ZebraAgent}

load_env() {
  set -a
  # shellcheck disable=SC1091
  . "$AGENT/deploy/local/stack.env"
  set +a
}

run_rbac() {
  load_env
  cd "$ROOT/ZebraRBAC"
  export PG_DB="$PG_DB_RBAC"
  exec "$ROOT/.venv-rbac/Scripts/python.exe" -m uvicorn app.main:app \
    --host "${ZEBRA_BIND:-127.0.0.1}" --port "${RBAC_PORT:-4122}"
}

run_rag() {
  load_env
  cd "$ROOT/ZebraRAG"
  export PG_DB="$PG_DB_RAG"
  exec "$ROOT/.venv-rag/Scripts/python.exe" -m uvicorn app.main:app \
    --host "${ZEBRA_BIND:-127.0.0.1}" --port "${RAG_PORT:-4124}"
}

migrate_rbac() {
  load_env
  cd "$ROOT/ZebraRBAC"
  export PG_DB="$PG_DB_RBAC"
  "$ROOT/.venv-rbac/Scripts/python.exe" - <<'PY'
from alembic import command
from alembic.config import Config
import os
url = (f"postgresql+psycopg2://{os.environ['PG_USER']}:{os.environ['PG_PASSWORD']}"
       f"@{os.environ['PG_SERVER']}/{os.environ['PG_DB']}")
cfg = Config("alembic.ini")
cfg.set_main_option("sqlalchemy.url", url)
command.upgrade(cfg, "head")
print("alembic upgrade done:", url.split("@")[-1])
PY
}

migrate_rag() {
  load_env
  cd "$ROOT/ZebraRAG"
  export PG_DB="$PG_DB_RAG"
  "$ROOT/.venv-rag/Scripts/python.exe" -m alembic upgrade head
}

case "${1:-all}" in
  rbac) mkdir -p "$ROOT/ZebraRBAC/logs"; migrate_rbac; run_rbac ;;
  rag)  mkdir -p "$ROOT/ZebraRAG/logs"; run_rag ;;   # RAG 启动时 create_all，无需 alembic
  migrate) migrate_rbac; migrate_rag ;;
  all)
    echo "请分别用两个终端：run-python.sh rbac / run-python.sh rag" >&2
    exit 2 ;;
  *) echo "usage: $0 rbac|rag|migrate" >&2; exit 2 ;;
esac
