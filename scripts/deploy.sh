#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════
# 一键部署：构建镜像 + 启动全部服务 + 等待健康 + 初始化
# ═══════════════════════════════════════════════════════════
set -euo pipefail
cd "$(dirname "$0")/.."

info()  { printf '\033[36m▶ %s\033[0m\n' "$*"; }
ok()    { printf '\033[32m✓ %s\033[0m\n' "$*"; }
warn()  { printf '\033[33m⚠ %s\033[0m\n' "$*"; }
fail()  { printf '\033[31m✗ %s\033[0m\n' "$*"; exit 1; }

[[ -f .env ]] || fail ".env 不存在，先执行：cp .env.example .env 并填写"

# 校验必填项
missing=()
for key in POSTGRES_PASSWORD MEILI_MASTER_KEY ADMIN_TOKEN; do
  value=$(grep -E "^${key}=" .env | head -1 | cut -d= -f2- || true)
  if [[ -z "$value" || "$value" == CHANGE_ME* ]]; then
    missing+=("$key")
  fi
done
[[ ${#missing[@]} -eq 0 ]] || fail ".env 中这些必填项还没设置：${missing[*]}"

# 可选项缺失只警告，系统有降级路径
for key in GITHUB_TOKEN LLM_API_KEY; do
  value=$(grep -E "^${key}=" .env | head -1 | cut -d= -f2- || true)
  [[ -n "$value" ]] || warn "$key 未配置，相关功能将降级运行"
done

command -v docker >/dev/null || fail "未安装 docker"
docker compose version >/dev/null 2>&1 || fail "未安装 docker compose v2"

info "构建镜像（首次约需 3-8 分钟）"
docker compose build

info "启动基础设施"
docker compose up -d postgres redis meilisearch

info "等待 PostgreSQL 就绪"
for i in $(seq 1 60); do
  if docker compose exec -T postgres pg_isready -q 2>/dev/null; then ok "PostgreSQL 就绪"; break; fi
  [[ $i -eq 60 ]] && fail "PostgreSQL 60 秒未就绪，查看：docker compose logs postgres"
  sleep 1
done

info "启动 API 与前端"
docker compose up -d api web

info "等待 API 健康检查通过（迁移会在启动时自动执行）"
for i in $(seq 1 90); do
  status=$(curl -fsS --max-time 3 http://127.0.0.1:8000/health 2>/dev/null | grep -o '"status":"[a-z]*"' || true)
  if [[ "$status" == '"status":"ok"' ]]; then ok "API 健康"; break; fi
  [[ $i -eq 90 ]] && { docker compose logs --tail 40 api; fail "API 90 秒未就绪"; }
  sleep 1
done

WEB_PORT=$(grep -E '^WEB_PORT=' .env | cut -d= -f2 || echo 3000)
for i in $(seq 1 60); do
  if curl -fsS --max-time 3 "http://127.0.0.1:${WEB_PORT:-3000}/" >/dev/null 2>&1; then ok "前端就绪"; break; fi
  [[ $i -eq 60 ]] && { docker compose logs --tail 40 web; fail "前端 60 秒未就绪"; }
  sleep 1
done

echo
ok "部署完成"
docker compose ps --format 'table {{.Name}}\t{{.Status}}\t{{.Ports}}'
echo
echo "站点：      http://<服务器IP>:${WEB_PORT:-3000}"
echo "API 文档：  http://127.0.0.1:8000/docs"
echo "健康检查：  curl http://127.0.0.1:8000/health"
echo
if [[ -z "$(grep -E '^GITHUB_TOKEN=' .env | cut -d= -f2)" ]]; then
  warn "还没配 GITHUB_TOKEN，无法采集真实数据。填好后执行："
  echo "  ./scripts/bootstrap-data.sh"
else
  echo "下一步：./scripts/bootstrap-data.sh  # 首次全量采集入库"
fi
