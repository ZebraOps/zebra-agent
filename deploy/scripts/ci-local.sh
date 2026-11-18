#!/usr/bin/env bash
# 本地 CI 闸门：push 之前跑一遍，红就不许推。
#
# 为什么不是「靠 GitLab CI」：仓库的 .gitlab-ci.yml 已经写好了（语法校验通过），
# 但当前 GitLab 账号未做身份验证，共享 runner 会直接拒绝执行——
# `POST /projects/.../pipeline` 返回 400 "Identity verification is required in order to run CI jobs"。
# 在身份验证或自建 runner 就位之前，这道本地闸门是唯一真正会拦住坏代码的东西。
#
# 用法：
#   bash deploy/scripts/ci-local.sh            # 全量（RAG 单测 + 平台 7 项自检）
#   bash deploy/scripts/ci-local.sh --fast     # 跳过 RAG 单测（只跑静态自检）
#   bash deploy/scripts/ci-local.sh --rag      # 只跑 RAG 单测
#
# 退出码：0 全绿；1 有失败项。
set -uo pipefail

AGENT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RAG="$(cd "$AGENT/../zebraops/ZebraRAG" 2>/dev/null && pwd || echo "")"
# 解释器探测：Windows 上 `python3` 常指向 Microsoft Store 的占位程序（一跑就 Permission denied），
# 所以必须真的试跑一次 -c 才算可用，不能只看 command -v 有没有结果。
detect_py() {
  for c in "${PY:-}" python3 python py; do
    [ -n "$c" ] || continue
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys' >/dev/null 2>&1; then
      command -v "$c"; return 0
    fi
  done
  return 1
}
PY="$(detect_py || true)"
if [ -z "$PY" ]; then echo "❌ 找不到可用的 python（试试 PY=/path/to/python）"; exit 2; fi
FAILED=0

# 自检脚本需要一个能登录的账号。口令只在 deploy/local/secrets.env（已 gitignore），
# 不写死在这里——写死的结果是：口令一换，闸门永远红在「用户名或密码错误」，
# 而真正要检查的项目一条都没跑。
_SECRETS="$(dirname "$0")/../local/secrets.env"
if [ -f "$_SECRETS" ]; then
  # shellcheck disable=SC1090
  set -a; . "$_SECRETS"; set +a
fi
export ADMIN_USER="${ADMIN_USER:-admin}"

step() { printf '\n▶ %s\n' "$1"; }
fail() { printf '❌ %s\n' "$1"; FAILED=1; }

run_rag() {
  step "ZebraRAG 单测（需要本机 PG + vector/pg_trgm 扩展）"
  if [ -z "$RAG" ]; then fail "找不到 $(dirname "$AGENT")/zebraops/ZebraRAG"; return; fi
  if [ ! -x "$RAG/.venv/Scripts/python.exe" ] && [ ! -x "$RAG/.venv/bin/python" ]; then
    fail "ZebraRAG/.venv 不存在（单测必须用仓库自带的 venv，缺 sqlalchemy 时会 101 个 fixture ERROR）"; return
  fi
  local py="$RAG/.venv/Scripts/python.exe"; [ -x "$py" ] || py="$RAG/.venv/bin/python"
  ( cd "$RAG" && PG_SERVER="${PG_SERVER:-127.0.0.1:15432}" "$py" -m pytest -q 2>&1 | tail -3 )
  [ "${PIPESTATUS[0]}" -eq 0 ] || fail "RAG 单测未通过"
}

run_static() {
  step "平台自检（10 项：系统地图 / 组件清单 / antd 间距 / 控件高度 / tsc / 配置项一致性 / 表格用法 / 角色越权 / 权限矩阵 / 验证器反向自检）"
  ( cd "$AGENT" && "$PY" deploy/scripts/check-all.py --fast 2>&1 | tail -12 )
  [ "${PIPESTATUS[0]}" -eq 0 ] || fail "平台自检未通过"
}

MODE="all"
case "${1:-}" in
  --fast) MODE="static" ;;
  --rag)  MODE="rag" ;;
  "")     ;;
  *) echo "未知参数：$1"; exit 2 ;;
esac

[ "$MODE" = "static" ] || run_rag
[ "$MODE" = "rag" ] || run_static

echo
if [ "$FAILED" -ne 0 ]; then
  echo "❌ 本地闸门未通过，不要 push"
  exit 1
fi
echo "✅ 本地闸门通过"
