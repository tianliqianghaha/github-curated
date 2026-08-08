import Link from 'next/link';

export const metadata = { title: 'API 文档 · GitHub 精品项目严选' };

const MATCH_ENDPOINTS = [
  { method: 'POST', path: '/v1/match', desc: '自然语言 / 场景 / 结构化 intent → 带理由的推荐' },
  { method: 'POST', path: '/v1/match/refine', desc: '追问细化，基于 session_id 多轮对话' },
  { method: 'POST', path: '/v1/compare', desc: '横向对比 2-4 个项目 + 选型建议' },
  { method: 'GET', path: '/v1/scenarios', desc: '场景模板列表' },
  { method: 'POST', path: '/v1/feedback', desc: '记录点击与有用/无用反馈' },
];
const BROWSE_ENDPOINTS = [
  { method: 'GET', path: '/v1/explore', desc: '结构化筛选 + 分页（全部筛选维度见下方参数）' },
  { method: 'GET', path: '/v1/explore/facets', desc: '筛选面板可选值 + 计数' },
  { method: 'GET', path: '/v1/search?q=', desc: '关键词搜索（Meilisearch，失败自动回退 PG）' },
  { method: 'GET', path: '/v1/autocomplete?q=', desc: '搜索框自动补全' },
  { method: 'GET', path: '/v1/projects/{id 或 owner/repo}', desc: '项目详情' },
  { method: 'GET', path: '/v1/projects/{id}/score', desc: '评分明细 + 雷达图数据' },
  { method: 'GET', path: '/v1/projects/{id}/history', desc: '增长历史快照' },
  { method: 'GET', path: '/v1/projects/{id}/similar', desc: '相似项目（向量最近邻）' },
  { method: 'GET', path: '/v1/projects/{id}/readme', desc: 'README 原文' },
  { method: 'GET', path: '/v1/categories', desc: '分类树' },
  { method: 'GET', path: '/v1/leaderboard?type=', desc: '排行榜：score/stars/depended/growth30/growth7/ai/newest' },
  { method: 'GET', path: '/v1/newly-added?days=7', desc: '近期新入选' },
  { method: 'GET', path: '/v1/stats', desc: '池子统计 + 漏斗数据' },
  { method: 'GET', path: '/v1/ai/overview', desc: 'AI 专区聚合' },
  { method: 'GET', path: '/v1/meta', desc: '站点元信息 + 完整筛选规则' },
];
const LINK_ENDPOINTS = [
  { method: 'POST', path: '/v1/intent/from-filters', desc: '筛选条件 → intent（帮我精选）' },
  { method: 'POST', path: '/v1/filters/from-intent', desc: 'intent 或项目 → 筛选条件（切换列表视图 / 找同类）' },
  { method: 'PUT', path: '/v1/my-stack', desc: '保存我的技术栈' },
  { method: 'GET', path: '/v1/my-stack/{session_id}', desc: '读取我的技术栈' },
];
const DIST_ENDPOINTS = [
  { method: 'GET', path: '/v1/export?format=json|csv|markdown&scope=all|ai|top100|featured', desc: '静态导出' },
  { method: 'GET', path: '/v1/rss?type=new|removed|trending', desc: 'RSS 订阅' },
  { method: 'GET', path: '/v1/newsletter/preview', desc: 'Newsletter 内容预览' },
  { method: 'GET', path: '/v1/mcp/tools', desc: 'MCP 工具列表' },
  { method: 'POST', path: '/v1/mcp/call', desc: 'MCP 工具调用（供 AI Agent 使用）' },
];
const ADMIN_ENDPOINTS = [
  { method: 'GET', path: '/v1/admin/dashboard', desc: '运营面板 + 监控告警' },
  { method: 'GET', path: '/v1/admin/projects?status=watch', desc: '观察池 / 各状态项目列表' },
  { method: 'POST', path: '/v1/admin/re-evaluate/{id}', desc: '手动重评单个项目' },
  { method: 'GET/POST/DELETE', path: '/v1/admin/blacklist', desc: '黑名单 CRUD（立即下架）' },
  { method: 'GET/POST/DELETE', path: '/v1/admin/whitelist', desc: '白名单 CRUD' },
  { method: 'PUT', path: '/v1/admin/capabilities/{id}', desc: '人工校准能力标签' },
  { method: 'PUT', path: '/v1/admin/display/{id}', desc: '编辑展示信息 / 设为精选' },
  { method: 'GET', path: '/v1/admin/change-log', desc: '审计日志' },
  { method: 'GET', path: '/v1/admin/query-log/analysis', desc: '查询日志分析（数据飞轮）' },
  { method: 'POST', path: '/v1/admin/jobs/{job_name}', desc: '手动触发流水线任务' },
  { method: 'POST', path: '/v1/admin/collect', desc: '手动采集指定仓库' },
  { method: 'POST', path: '/v1/admin/rules/reload', desc: '热加载 rules.yaml' },
];

const EXPLORE_PARAMS = [
  ['q', '关键词'],
  ['repo_kind', 'software,list,tutorial,docs,config,dataset'],
  ['is_ai_related', 'true=仅AI / false=排除AI / 省略=全部'],
  ['ai_category', 'llm,agent,rag,generative,training,inference,mlops,cv,nlp,speech,multimodal,ml-framework,ai-tool'],
  ['language', 'Python,Go,Rust,…'],
  ['license', 'MIT,Apache-2.0,…'],
  ['license_permissive', 'true = 仅宽松协议'],
  ['min_stars / max_stars', 'Stars 范围'],
  ['min_depended / max_depended', '被依赖数范围'],
  ['min_score / max_score', '评分范围'],
  ['min_contributors / max_contributors', 'Contributors 范围'],
  ['active_within_days', '7 / 30 / 90 / 365'],
  ['setup_complexity', '1,2,3,4,5'],
  ['team_fit', 'solo,small-team,any'],
  ['capability_tags', '能力标签，逗号分隔'],
  ['tags_mode', 'any（默认）/ all'],
  ['use_cases', '适用场景，逗号分隔'],
  ['tech_stack', '技术栈标签，逗号分隔'],
  ['category', '分类 slug'],
  ['hide_risky', 'true = 隐藏有风险标记的'],
  ['featured_only', 'true = 仅编辑精选'],
  ['sort', 'total_score / stars / depended / growth / recent / setup / contributors'],
  ['order', 'asc / desc'],
  ['page / per_page', '分页，per_page 上限 100'],
];

function EndpointTable({ title, endpoints }: { title: string; endpoints: { method: string; path: string; desc: string }[] }) {
  return (
    <section className="card">
      <h2 className="mb-3 text-sm font-medium text-slate-300">{title}</h2>
      <div className="space-y-1.5">
        {endpoints.map((endpoint) => (
          <div key={endpoint.path + endpoint.method} className="flex flex-wrap items-baseline gap-2 text-xs">
            <span className={`shrink-0 rounded px-1.5 py-0.5 font-mono ${
              endpoint.method.startsWith('GET') ? 'bg-emerald-950/50 text-emerald-400' : 'bg-blue-950/50 text-blue-400'
            }`}>
              {endpoint.method}
            </span>
            <code className="font-mono text-slate-300">{endpoint.path}</code>
            <span className="text-slate-500">{endpoint.desc}</span>
          </div>
        ))}
      </div>
    </section>
  );
}

export default function ApiDocsPage() {
  return (
    <div className="mx-auto max-w-3xl space-y-5 pb-24">
      <header>
        <h1 className="text-2xl font-bold text-white">API 文档</h1>
        <p className="mt-2 text-sm text-slate-400">
          公开接口只返回 <code className="font-mono text-slate-300">status=active</code> 的项目，无需鉴权。
          管理接口需要 <code className="font-mono text-slate-300">X-Admin-Token</code> 请求头。
        </p>
        <p className="mt-2 text-sm text-slate-500">
          交互式文档（Swagger UI）：<a href="/api/docs" className="link">/api/docs</a>
          {' · '}OpenAPI Schema：<a href="/api/openapi.json" className="link">/api/openapi.json</a>
        </p>
      </header>

      <EndpointTable title="AI 匹配" endpoints={MATCH_ENDPOINTS} />
      <EndpointTable title="筛选浏览" endpoints={BROWSE_ENDPOINTS} />
      <EndpointTable title="双向联动 / 我的技术栈" endpoints={LINK_ENDPOINTS} />
      <EndpointTable title="数据分发" endpoints={DIST_ENDPOINTS} />
      <EndpointTable title="管理接口（需 X-Admin-Token）" endpoints={ADMIN_ENDPOINTS} />

      <section className="card">
        <h2 className="mb-3 text-sm font-medium text-slate-300">/v1/explore 全部参数</h2>
        <table className="w-full text-left text-xs">
          <tbody>
            {EXPLORE_PARAMS.map(([name, desc]) => (
              <tr key={name} className="border-t border-ink-line/60">
                <td className="w-1/3 py-1.5 pr-3 font-mono text-slate-300">{name}</td>
                <td className="py-1.5 text-slate-500">{desc}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2 className="mb-3 text-sm font-medium text-slate-300">调用示例</h2>
        <pre className="overflow-x-auto rounded-md bg-ink p-3 font-mono text-xs leading-relaxed text-slate-400">
{`# AI 匹配
curl -X POST https://your-domain/api/v1/match \\
  -H 'Content-Type: application/json' \\
  -d '{"query": "给公司搭内部知识库，私有化，RAG，2个后端，Python栈"}'

# 结构化筛选
curl 'https://your-domain/api/v1/explore?language=Go&license_permissive=true\\
&min_stars=5000&min_depended=100&capability_tags=api-gateway&sort=total_score'

# 对比
curl -X POST https://your-domain/api/v1/compare \\
  -H 'Content-Type: application/json' \\
  -d '{"repo_ids": [123, 456], "intent": {"capabilities_needed": ["rag"]}}'`}
        </pre>
      </section>

      <section className="card">
        <h2 className="mb-2 text-sm font-medium text-slate-300">MCP Server（供 AI Agent 直接调用）</h2>
        <p className="text-sm text-slate-400">
          Cursor / Claude Desktop 等工具可以把本站接成 MCP 工具，让 AI 助手直接查询选型建议。
        </p>
        <pre className="mt-2 overflow-x-auto rounded-md bg-ink p-3 font-mono text-xs text-slate-400">
{`curl -X POST https://your-domain/api/v1/mcp/call \\
  -H 'Content-Type: application/json' \\
  -d '{"name": "find_github_projects",
       "arguments": {"query": "本地部署大模型推理", "max_results": 3}}'`}
        </pre>
        <p className="mt-2 text-xs text-slate-500">
          可用工具：find_github_projects / compare_projects / get_project_details
        </p>
      </section>

      <Link href="/about" className="link inline-block text-sm">← 了解筛选方法论</Link>
    </div>
  );
}
