#!/usr/bin/env bash
# 本机开发模式启动 API（连 docker 里的 PG/Redis/Meili）
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
export DATABASE_URL="postgresql://${POSTGRES_USER:-postgres}:${POSTGRES_PASSWORD}@localhost:5432/${POSTGRES_DB:-gh_curated}"
export MEILISEARCH_URL=http://localhost:7700
export REDIS_URL=redis://localhost:6379/0
export RULES_PATH="$(pwd)/config/rules.yaml"
export SCHEDULER_ENABLED=${SCHEDULER_ENABLED:-false}
exec api/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir api "$@"
