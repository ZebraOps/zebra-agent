#!/usr/bin/env bash
# 本地起 ZebraRBAC / ZebraRAG（Python，本机 venv 直跑）
# 用法：bash deploy/local/run-python.sh rbac|rag|migrate
set -euo pipefail

ROOT=${ZEBRAOPS_ROOT:-F:/code/zebraops}
AGENT=${ZEBRAAGENT_ROOT:-F:/code/ZebraAgent}

# 解释器解析：本仓库的 .venv 优先，其次根目录的 .venv-<名字>，最后系统 python。
# 原来写死 $ROOT/.venv-rbac —— 那个目录不在时，报的是 "No module named uvicorn"，
# 从错误里看不出是解释器选错，排查会绕远路。这里显式挑一个能 import uvicorn 的，
# 一个都挑不到就直接说清该建哪个环境。
resolve_py() {
  local repo=$1 tag=$2 cand
  for cand in \
      "$ROOT/$repo/.venv/Scripts/python.exe" \
      "$ROOT/.venv-$tag/Scripts/python.exe" \
      "$ROOT/$repo/venv/Scripts/python.exe" \
      "$ROOT/$repo/.venv/bin/python" \
      "$ROOT/.venv-$tag/bin/python"; do
    if [ -x "$cand" ] && "$cand" -c 'import uvicorn' >/dev/null 2>&1; then
      printf '%s\n' "$cand"
      return 0
    fi
  done
  printf '找不到能跑 uvicorn 的 python。试过：%s/.venv-%s 与 %s/%s/.venv\n' "$ROOT" "$tag" "$ROOT" "$repo" >&2
  printf '先装依赖：%s/%s/.venv/Scripts/python.exe -m pip install -r %s/%s/requirements.txt\n' \
    "$ROOT" "$repo" "$ROOT" "$repo" >&2
  return 1
}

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
  local py; py=$(resolve_py ZebraRBAC rbac)
  exec "$py" -m uvicorn app.main:app \
    --host "${ZEBRA_BIND:-127.0.0.1}" --port "${RBAC_PORT:-4122}"
}

run_rag() {
  load_env
  cd "$ROOT/ZebraRAG"
  export PG_DB="$PG_DB_RAG"
  local py; py=$(resolve_py ZebraRAG rag)
  exec "$py" -m uvicorn app.main:app \
    --host "${ZEBRA_BIND:-127.0.0.1}" --port "${RAG_PORT:-4124}"
}

migrate_rbac() {
  load_env
  cd "$ROOT/ZebraRBAC"
  export PG_DB="$PG_DB_RBAC"
  local py; py=$(resolve_py ZebraRBAC rbac)
  "$py" - <<'PY'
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
  local py; py=$(resolve_py ZebraRAG rag)
  "$py" -m alembic upgrade head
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
