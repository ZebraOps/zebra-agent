#!/usr/bin/env bash
# 清理过期的备份目录（被 backup-drill.sh 在**备份成功之后**调用）。
#
# 为什么单独一个脚本：清理逻辑要能被单独测（造几个旧目录、跑一遍、看删了哪些），
# 而跑完整的 backup-drill.sh 需要真数据库。分开之后单测不用碰 PG。
#
# 目录命名约定：BACKUP_DIR/20261118-023028/（时间戳，字典序即时间序）
#
# 两条安全线：
#   1. 只删「超过 N 天」的，且**至少保留 N 份**——天数配错也不会把备份删光。
#   2. 备份失败时调用方不许调它（备份失败还删旧的，等于连退路一起扔）。
#
# 用法：
#   bash deploy/scripts/backup-prune.sh                    # 默认 7 天、至少保留 2 份
#   BACKUP_DIR=/tmp/bk KEEP_DAYS=30 bash backup-prune.sh
#   bash deploy/scripts/backup-prune.sh --dry-run          # 只打印要删什么
set -uo pipefail

BACKUP_DIR="${BACKUP_DIR:-F:/backups/zebraops}"
KEEP_DAYS="${KEEP_DAYS:-7}"
KEEP_MIN="${KEEP_MIN:-2}"
DRY_RUN=0
[ "${1:-}" = "--dry-run" ] && DRY_RUN=1

if ! [ "$KEEP_DAYS" -gt 0 ] 2>/dev/null; then
  echo "保留策略：未启用（KEEP_DAYS=$KEEP_DAYS）"
  exit 0
fi

if [ ! -d "$BACKUP_DIR" ]; then
  echo "保留策略：目录不存在（$BACKUP_DIR），跳过"
  exit 0
fi

all=()
while IFS= read -r d; do all+=("$d"); done < <(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '20*' | sort)

total=${#all[@]}
if [ "$total" -le "$KEEP_MIN" ]; then
  echo "保留策略：共 $total 份（≤ 最少保留 $KEEP_MIN 份），不清理"
  exit 0
fi

deleted=0
idx=0
for d in "${all[@]}"; do
  idx=$((idx+1))
  # 最后 KEEP_MIN 份永远不动
  [ "$idx" -gt "$((total-KEEP_MIN))" ] && break
  if [ -n "$(find "$d" -maxdepth 0 -mtime +"$KEEP_DAYS" 2>/dev/null)" ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
      echo "  将清理 $(basename "$d")（$(du -sh "$d" 2>/dev/null | cut -f1)）"
    else
      rm -rf "$d" && deleted=$((deleted+1)) && echo "  已清理 $(basename "$d")"
    fi
  fi
done

if [ "$DRY_RUN" -eq 1 ]; then
  echo "保留策略（演练）：保留 $KEEP_DAYS 天（至少 $KEEP_MIN 份），现存 $total 份"
else
  echo "保留策略：保留 $KEEP_DAYS 天（至少 $KEEP_MIN 份），本轮清理 $deleted 份，现存 $((total-deleted)) 份"
fi
