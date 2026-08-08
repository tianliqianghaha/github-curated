#!/usr/bin/env bash
# 备份：PG 逻辑备份 + Meilisearch 快照 + 配置（对应需求文档第六章 备份与容灾）
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a

BACKUP_DIR="${BACKUP_DIR:-./backups}"
STAMP=$(date +%Y%m%d-%H%M%S)
mkdir -p "$BACKUP_DIR"

echo "▶ PostgreSQL 逻辑备份"
docker compose exec -T postgres pg_dump -U "${POSTGRES_USER:-postgres}" \
  -d "${POSTGRES_DB:-gh_curated}" --clean --if-exists \
  | gzip > "$BACKUP_DIR/pg-$STAMP.sql.gz"
echo "  → $BACKUP_DIR/pg-$STAMP.sql.gz ($(du -h "$BACKUP_DIR/pg-$STAMP.sql.gz" | cut -f1))"

echo "▶ Meilisearch 快照"
if curl -fsS -X POST "http://127.0.0.1:7700/dumps" \
     -H "Authorization: Bearer $MEILI_MASTER_KEY" --max-time 30 >/dev/null 2>&1; then
  echo "  → 已触发 dump（文件在 meilidata volume 的 /meili_data/dumps 内）"
else
  echo "  ⚠ Meilisearch dump 触发失败，索引可从 PG 全量重建，不阻塞恢复"
fi

echo "▶ 配置与规则"
tar czf "$BACKUP_DIR/config-$STAMP.tar.gz" config/ docker-compose.yml db/ 2>/dev/null
echo "  → $BACKUP_DIR/config-$STAMP.tar.gz"

# 只保留最近 14 份，避免磁盘被塞满
find "$BACKUP_DIR" -name 'pg-*.sql.gz' -type f | sort -r | tail -n +15 | xargs -r rm -f
find "$BACKUP_DIR" -name 'config-*.tar.gz' -type f | sort -r | tail -n +15 | xargs -r rm -f

echo "✓ 备份完成"
echo
echo "恢复方式："
echo "  gunzip -c $BACKUP_DIR/pg-$STAMP.sql.gz | docker compose exec -T postgres psql -U ${POSTGRES_USER:-postgres} -d ${POSTGRES_DB:-gh_curated}"
echo "  然后：curl -X POST http://127.0.0.1:8000/v1/admin/jobs/sync_search?full=true -H \"X-Admin-Token: \$ADMIN_TOKEN\""
