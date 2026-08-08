#!/usr/bin/env bash
# 运维巡检：健康 + 监控告警 + 任务状态（对应需求文档第十三章）
set -uo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env 2>/dev/null || true; set +a
API="${API_URL:-http://127.0.0.1:8000}"

echo "═══ 服务健康 ═══"
curl -fsS --max-time 10 "$API/health" | python3 -m json.tool 2>/dev/null || echo "✗ API 不可达"

echo
echo "═══ 容器状态 ═══"
docker compose ps --format 'table {{.Name}}\t{{.Status}}' 2>/dev/null || echo "docker compose 不可用"

echo
echo "═══ 资源占用 ═══"
docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}' 2>/dev/null | head -6

if [[ -n "${ADMIN_TOKEN:-}" ]]; then
  echo
  echo "═══ 运营面板告警 ═══"
  curl -fsS --max-time 20 "$API/v1/admin/dashboard" -H "X-Admin-Token: $ADMIN_TOKEN" \
    | python3 -c "
import sys, json
d = json.load(sys.stdin)
p = d['pool']
print(f\"池子: active={p['active']} watch={p['watch']} removed={p['removed']} 均分={p['avg_score']} 有风险={p['risky']}\")
c = d['capabilities']
print(f\"能力画像: {c['total']} 条, 有向量 {c['with_embedding']}, LLM生成 {c['by_llm']}, 已审核 {c['reviewed']}\")
q = d['queries_7d']
print(f\"7天查询: {q['total_7d']} 次, 无结果 {q['zero_result']}, 点击 {q['clicked']}, 负反馈 {q['negative']}, 均延迟 {q['avg_latency_ms']}ms\")
print(f\"LLM 用量: {d['llm_usage']['calls']} 次, 估算花费 ¥{d['llm_usage']['cost_cny']}\")
print(f\"Meilisearch: {'健康' if d['meilisearch']['healthy'] else '异常'}, {d['meilisearch']['documents']} 文档\")
print()
for job in d['jobs']:
    mark = '✓' if job['status'] == 'success' else ('…' if job['status']=='running' else '✗')
    print(f\"  {mark} {job['job_name']}: {job['status']} @ {job['started_at']}\")
    if job.get('error'): print(f\"      {job['error'][:150]}\")
print()
if d['alerts']:
    print('⚠ 告警:')
    for a in d['alerts']: print(f\"  [{a['level']}] {a['metric']}: {a['message']}\")
else:
    print('✓ 无告警')
" 2>/dev/null || echo "面板解析失败"
fi
