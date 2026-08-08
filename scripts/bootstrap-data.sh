#!/usr/bin/env bash
# 首次数据初始化：发现候选 → 采集 → 漏斗评估 → 能力画像 → 索引
# 对应需求文档 Phase 0 的"首次全量入库，验证 ≤1万目标"
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a

API="${API_URL:-http://127.0.0.1:8000}"
LIMIT="${1:-500}"   # 首次发现的候选数量上限

info() { printf '\033[36m▶ %s\033[0m\n' "$*"; }
ok()   { printf '\033[32m✓ %s\033[0m\n' "$*"; }

[[ -n "${ADMIN_TOKEN:-}" ]] || { echo "ADMIN_TOKEN 未配置"; exit 1; }
if [[ -z "${GITHUB_TOKEN:-}" ]]; then
  echo "⚠ GITHUB_TOKEN 未配置：只能用匿名 REST（60次/小时），拿不到 commit 统计和 contributors，"
  echo "  绝大多数项目会因 min_contributors 被淘汰。强烈建议先配 token。"
  read -r -p "仍要继续？(y/N) " answer
  [[ "$answer" == y || "$answer" == Y ]] || exit 1
fi

call() {
  curl -fsS -X POST "$API/v1/admin/jobs/$1" \
    -H "X-Admin-Token: $ADMIN_TOKEN" --max-time "${2:-3600}"
}

info "1/6 发现候选并采集（上限 $LIMIT，按 stars 分段规避 Search API 1000 条上限）"
curl -fsS -X POST "$API/v1/admin/jobs/weekly_full?limit=$LIMIT" \
  -H "X-Admin-Token: $ADMIN_TOKEN" --max-time 7200 | head -c 2000
echo

info "2/6 增长快照（首次没有历史，增长字段为 0，需连续跑满 30 天才有完整口径）"
call snapshot_growth 300 | head -c 400; echo

info "3/6 全量漏斗评估"
call evaluate 3600 | head -c 2000; echo

info "4/6 生成能力画像 + Embedding"
curl -fsS -X POST "$API/v1/admin/jobs/capabilities?full=true" \
  -H "X-Admin-Token: $ADMIN_TOKEN" --max-time 7200 | head -c 800
echo

info "5/6 重建向量索引"
call rebuild_vector_index 600; echo

info "6/6 同步 Meilisearch + Redis"
curl -fsS -X POST "$API/v1/admin/jobs/sync_search?full=true" \
  -H "X-Admin-Token: $ADMIN_TOKEN" --max-time 1800 | head -c 300; echo
call refresh_redis 600 | head -c 300; echo

echo
ok "初始化完成，池子现状："
curl -fsS "$API/v1/stats" | python3 -m json.tool 2>/dev/null | head -20 || true
echo
echo "验证目标（需求文档 3.3）：最终精品池应 ≤ 1 万。"
echo "如果偏离太多，用 ./scripts/calibrate-scoring.py 查看分数分布并调 config/rules.yaml 阈值。"
