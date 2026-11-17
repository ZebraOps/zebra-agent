#!/usr/bin/env bash
# 备份 + 恢复演练：dump 四个库 → 恢复到临时库 → 比对行数。
#
# 为什么必须「恢复」而不只是「备份成功」：pg_dump 退出码 0 只证明它读到了数据，
# 不证明这份备份能恢复到某个可用状态。真正要回答的问题是「删库后多久能回来」，
# 那只能靠一次真实恢复来量。所以这个脚本每次都会做一次完整恢复演练。
#
# 用法：
#   bash deploy/scripts/backup-drill.sh                  # 备份 + 恢复到临时库并比对，然后删掉临时库
#   bash deploy/scripts/backup-drill.sh --keep           # 保留临时库（排查时用）
#   BACKUP_DIR=D:/zb-backup bash deploy/scripts/backup-drill.sh
#
# 退出码：0 = 备份与恢复都通过且行数一致；1 = 有不一致或失败。
set -uo pipefail

CONTAINER="${PG_CONTAINER:-zebra-pg}"
PGUSER="${PG_USER:-zebra}"
DBS="${DBS:-zebra_rbac zebra_gateway zebra_cicd zebra_rag}"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="${BACKUP_DIR:-F:/backups/zebraops}"
OUT="$BACKUP_DIR/$STAMP"
KEEP=0
[ "${1:-}" = "--keep" ] && KEEP=1

mkdir -p "$OUT"
FAILED=0
T_ALL0=$(date +%s)

printf '备份目录: %s\n\n' "$OUT"

# 每个库的「关键表」——行数比对只比这些，因为有些表是日志/统计，恢复期间可能变动
key_tables() {
  case "$1" in
    zebra_rbac)     echo "users roles functions role_functions" ;;
    zebra_gateway)  echo "service_routes whitelist_routes" ;;
    zebra_cicd)     echo "repos applications deploy_tasks platform_config agent_tool agent_model" ;;
    zebra_rag)      echo "collections documents chunks document_versions query_history" ;;
  esac
}

for db in $DBS; do
  printf '▶ %s\n' "$db"
  file="$OUT/$db.dump"
  T0=$(date +%s)

  if ! docker exec "$CONTAINER" pg_dump -U "$PGUSER" -d "$db" --no-owner --no-privileges -Fc -f "/tmp/$db.dump" 2>"$OUT/$db.dump.err"; then
    echo "  ❌ dump 失败：$(head -2 "$OUT/$db.dump.err")"; FAILED=1; continue
  fi
  docker cp "$CONTAINER:/tmp/$db.dump" "$file" >/dev/null 2>&1 || { echo "  ❌ 拷贝失败"; FAILED=1; continue; }
  docker exec "$CONTAINER" rm -f "/tmp/$db.dump" >/dev/null 2>&1 || true

  size=$(du -h "$file" | cut -f1)
  T1=$(date +%s)
  printf '  备份完成 %s（%ss）\n' "$size" "$((T1-T0))"

  # ---- 恢复演练 ----
  restore_db="${db}_restore"
  docker exec "$CONTAINER" psql -U "$PGUSER" -d postgres -q -c "DROP DATABASE IF EXISTS $restore_db" >/dev/null 2>&1
  if ! docker exec "$CONTAINER" psql -U "$PGUSER" -d postgres -q -c "CREATE DATABASE $restore_db" >/dev/null 2>&1; then
    echo "  ❌ 建临时库失败"; FAILED=1; continue
  fi
  # 向量列/扩展：恢复前先把扩展建好，否则 chunks.embedding 的 vector 类型找不到
  docker exec "$CONTAINER" psql -U "$PGUSER" -d "$restore_db" -q \
    -c "CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_trgm" >/dev/null 2>&1 || true

  T2=$(date +%s)
  if ! docker exec -i "$CONTAINER" pg_restore -U "$PGUSER" -d "$restore_db" --no-owner --no-privileges \
        --exit-on-error < "$file" >"$OUT/$db.restore.log" 2>&1; then
    echo "  ❌ 恢复失败：$(grep -m1 -i error "$OUT/$db.restore.log" | head -c 160)"
    FAILED=1
  else
    T3=$(date +%s)
    printf '  恢复完成（%ss）\n' "$((T3-T2))"
    # 行数比对
    for t in $(key_tables "$db"); do
      a=$(docker exec "$CONTAINER" psql -U "$PGUSER" -d "$db" -tAc "select count(*) from $t" 2>/dev/null | tr -d ' \r')
      b=$(docker exec "$CONTAINER" psql -U "$PGUSER" -d "$restore_db" -tAc "select count(*) from $t" 2>/dev/null | tr -d ' \r')
      if [ -z "$a" ] || [ "$a" != "$b" ]; then
        echo "  ❌ $t: 源 $a ≠ 恢复 $b"; FAILED=1
      else
        printf '  ✅ %-18s %s 行\n' "$t" "$a"
      fi
    done
  fi

  if [ "$KEEP" -eq 1 ]; then echo "  （保留 $restore_db）"; else
    docker exec "$CONTAINER" psql -U "$PGUSER" -d postgres -q -c "DROP DATABASE IF EXISTS $restore_db" >/dev/null 2>&1
  fi
  echo
done

T_ALL1=$(date +%s)
total_size=$(du -sh "$OUT" | cut -f1)
echo "──────────────────────────────────"
printf '总计：%s，耗时 %ss\n' "$total_size" "$((T_ALL1-T_ALL0))"
if [ "$FAILED" -ne 0 ]; then
  echo "❌ 备份/恢复演练未通过"
  exit 1
fi
echo "✅ 备份与恢复演练通过（四个库行数一致）"
echo "   恢复方式：docker exec -i $CONTAINER pg_restore -U $PGUSER -d <目标库> --no-owner --clean < $OUT/<库>.dump"

# 轮转：只保留最近 N 天的备份目录。
# 不做轮转的后果不是「磁盘满」（1.5MB 太小），而是「半年后没人知道哪份能用」——
# 目录会一直堆，而我们对旧目录里的备份从来没有验证过。
KEEP_DAYS="${KEEP_DAYS:-14}"
pruned=0
for d in "$BACKUP_DIR"/*/; do
  [ -d "$d" ] || continue
  [ "$(cd "$d" && pwd)" = "$(cd "$OUT" && pwd)" ] && continue
  if [ -n "$(find "$d" -maxdepth 0 -mtime +"$KEEP_DAYS" 2>/dev/null)" ]; then
    rm -rf "$d" && pruned=$((pruned+1))
  fi
done
[ "$pruned" -gt 0 ] && echo "   已清理 $pruned 份超过 ${KEEP_DAYS} 天的旧备份"
