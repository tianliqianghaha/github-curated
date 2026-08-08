import Link from 'next/link';
import { HomeSearch } from '@/components/HomeSearch';
import { formatCount, projectHref } from '@/lib/format';
import { safeGet } from '@/lib/api';
import type { MetaResponse, Project, Scenario, StatsResponse } from '@/lib/types';

export const revalidate = 300;

export default async function HomePage() {
  const [meta, scenarioData, stats, newly, trending] = await Promise.all([
    safeGet<MetaResponse>('/v1/meta', 300),
    safeGet<{ scenarios: Scenario[] }>('/v1/scenarios', 600),
    safeGet<StatsResponse>('/v1/stats', 300),
    safeGet<{ count: number; results: Project[] }>('/v1/newly-added?days=7&limit=5', 300),
    safeGet<{ results: Project[] }>('/v1/leaderboard?type=growth30&limit=5', 300),
  ]);

  const active = meta?.pool.active ?? stats?.totals.active ?? 0;
  const scenarios = scenarioData?.scenarios ?? [];

  return (
    <div className="mx-auto max-w-3xl">
      <section className="py-8 text-center">
        <h1 className="text-3xl font-bold text-white sm:text-4xl">找到真正能用的 GitHub 项目</h1>
        <p className="mt-3 text-slate-400">
          {active > 0 ? (
            <>
              <span className="font-mono text-accent">{active.toLocaleString()}</span> 个经过严格验证的生产级项目
            </>
          ) : (
            '项目池正在构建中'
          )}
          {stats?.totals.ai_active ? (
            <> · 其中 AI 相关 <span className="font-mono text-accent">{stats.totals.ai_active.toLocaleString()}</span> 个</>
          ) : null}
        </p>
        <p className="mt-1.5 text-sm text-slate-500">
          不是热度排行榜，是需求匹配引擎 —— 带着需求来，带着答案走
        </p>
      </section>

      <HomeSearch scenarios={scenarios} />

      <div className="mt-10 space-y-6 border-t border-ink-line pt-6">
        <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
          <Link href="/explore" className="link">📋 全部项目列表 →</Link>
          <Link href="/ai" className="link">🤖 AI 专区 →</Link>
          <Link href="/leaderboard" className="link">📈 排行榜 →</Link>
          <Link href="/about" className="link">📖 我们怎么筛的 →</Link>
        </div>

        {newly && newly.results.length > 0 && (
          <section>
            <h2 className="mb-2 text-sm font-medium text-slate-300">🔥 本周新入选 ({newly.count})</h2>
            <ul className="space-y-1.5">
              {newly.results.map((project) => (
                <li key={project.repo_id} className="flex items-baseline gap-2 text-sm">
                  <Link href={projectHref(project.full_name)} className="font-mono text-slate-300 hover:text-accent">
                    {project.full_name}
                  </Link>
                  <span className="font-mono text-xs text-slate-600">
                    ⭐{formatCount(project.stars)} · {project.total_score}分
                  </span>
                  <span className="truncate text-xs text-slate-500">
                    {project.capability_summary ?? project.description}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {trending && trending.results.length > 0 && (
          <section>
            <h2 className="mb-2 text-sm font-medium text-slate-300">📈 30天增长 Top 5</h2>
            <ul className="space-y-1.5">
              {trending.results.map((project) => (
                <li key={project.repo_id} className="flex items-baseline gap-2 text-sm">
                  <Link href={projectHref(project.full_name)} className="font-mono text-slate-300 hover:text-accent">
                    {project.full_name}
                  </Link>
                  {project.star_gain_30d > 0 && (
                    <span className="font-mono text-xs text-emerald-500">+{formatCount(project.star_gain_30d)}⭐</span>
                  )}
                  <span className="truncate text-xs text-slate-500">
                    {project.capability_summary ?? project.description}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {active === 0 && (
          <div className="card border-amber-900/40 bg-amber-950/20 text-sm text-amber-200/90">
            <p className="font-medium">项目池还是空的</p>
            <p className="mt-1.5 text-amber-200/70">
              需要先配置 <code className="font-mono">GITHUB_TOKEN</code> 并运行采集任务：
            </p>
            <pre className="mt-2 overflow-x-auto rounded-md bg-ink p-2.5 font-mono text-xs text-slate-400">
{`curl -X POST localhost:8000/v1/admin/jobs/weekly_full \\
  -H "X-Admin-Token: $ADMIN_TOKEN"`}
            </pre>
          </div>
        )}
      </div>
    </div>
  );
}
