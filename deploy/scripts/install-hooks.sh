#!/usr/bin/env bash
# 给 ZebraAgent / ZebraRAG 装 pre-push 钩子：本地闸门红就不许推。
#
# 为什么用 pre-push 而不是 pre-commit：commit 是本地动作，随时可以 amend；
# push 才是「把坏代码交给别人」的那一刻，也是最容易冲动执行的时刻。
#
# 跳过（确实要推 WIP）：ZEBRA_SKIP_CI=1 git push
set -uo pipefail

AGENT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ZEBRAOPS="$(cd "$AGENT/../zebraops" 2>/dev/null && pwd || echo "")"

HOOK_BODY='#!/usr/bin/env bash
# 由 ZebraAgent deploy/scripts/install-hooks.sh 生成：push 前跑本地 CI 闸门
if [ "${ZEBRA_SKIP_CI:-0}" = "1" ]; then
  echo "⚠ ZEBRA_SKIP_CI=1，跳过本地闸门"
  exit 0
fi
exec bash "$(git rev-parse --show-toplevel)/deploy/scripts/ci-local.sh"
'

install_one() {
  local repo="$1" hook="$2"
  [ -d "$repo/.git" ] || { echo "跳过（不是仓库）：$repo"; return; }
  printf '%s' "$hook" > "$repo/.git/hooks/pre-push"
  chmod +x "$repo/.git/hooks/pre-push"
  echo "✅ 已安装：$repo/.git/hooks/pre-push"
}

install_one "$AGENT" "$HOOK_BODY"

# RAG 仓库没有 deploy/scripts，钩子直接调本地 pytest（用仓库自带 venv）
if [ -n "$ZEBRAOPS" ] && [ -d "$ZEBRAOPS/ZebraRAG/.git" ]; then
  cat > "$ZEBRAOPS/ZebraRAG/.git/hooks/pre-push" <<'RAG'
#!/usr/bin/env bash
if [ "${ZEBRA_SKIP_CI:-0}" = "1" ]; then echo "⚠ ZEBRA_SKIP_CI=1，跳过"; exit 0; fi
cd "$(git rev-parse --show-toplevel)" || exit 1
PY=.venv/Scripts/python.exe; [ -x "$PY" ] || PY=.venv/bin/python
[ -x "$PY" ] || { echo "❌ ZebraRAG/.venv 不存在，无法跑单测"; exit 1; }
echo "▶ ZebraRAG 单测"
PG_SERVER="${PG_SERVER:-127.0.0.1:15432}" "$PY" -m pytest -q 2>&1 | tail -3
exit "${PIPESTATUS[0]}"
RAG
  chmod +x "$ZEBRAOPS/ZebraRAG/.git/hooks/pre-push"
  echo "✅ 已安装：$ZEBRAOPS/ZebraRAG/.git/hooks/pre-push"
fi

echo
echo "测试一下：cd $AGENT && bash deploy/scripts/ci-local.sh --fast"
