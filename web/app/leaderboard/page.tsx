import Link from 'next/link';
import { ProjectCard } from '@/components/ProjectCard';
import { safeGet } from '@/lib/api';
import type { Project } from '@/lib/types';

export const metadata = { title: '排行榜 · GitHub 精品项目严选' };
export const revalidate = 300;

const BOARDS = [
  { key: 'score', label: '综合评分', desc: '8维100分制的总分排序' },
  { key: 'stars', label: 'Stars', desc: '纯人气，仅作参考' },
  { key: 'depended', label: '被依赖数', desc: '最能说明"真实生产有用"' },
  { key: 'growth30', label: '30天增长', desc: '新晋热门' },
  { key: 'growth7', label: '7天增长', desc: '本周风口' },
  { key: 'ai', label: 'AI 项目', desc: 'AI 相关项目单独排' },
  { key: 'newest', label: '最新入选', desc: '刚通过筛选进池的' },
];

export default async function LeaderboardPage({
  searchParams,
}: {
  searchParams: { type?: string };
}) {
  const type = BOARDS.some((b) => b.key === searchParams.type) ? searchParams.type! : 'score';
  const board = BOARDS.find((b) => b.key === type)!;
  const data = await safeGet<{ results: (Project & { rank: number })[] }>(
    `/v1/leaderboard?type=${type}&limit=30`,
    300,
  );

  return (
    <div className="mx-auto max-w-3xl pb-24">
      <h1 className="text-2xl font-bold text-white">排行榜</h1>
      <p className="mt-1.5 text-sm text-slate-500">
        排行榜只是入口，真正的选型建议请用
        <Link href="/" className="link mx-1">AI 匹配</Link>
        —— 榜首未必适合你。
      </p>

      <div className="mt-5 flex flex-wrap gap-1.5">
        {BOARDS.map((item) => (
          <Link
            key={item.key}
            href={`/leaderboard?type=${item.key}`}
            className={`rounded-md border px-2.5 py-1.5 text-xs transition-colors ${
              item.key === type
                ? 'border-accent bg-accent-soft text-accent'
                : 'border-ink-line text-slate-400 hover:border-slate-600'
            }`}
          >
            {item.label}
          </Link>
        ))}
      </div>
      <p className="mt-2 text-xs text-slate-600">{board.desc}</p>

      <div className="mt-5 space-y-3">
        {data?.results.length ? (
          data.results.map((project) => (
            <ProjectCard key={project.repo_id} project={project} rank={project.rank} />
          ))
        ) : (
          <div className="card text-center text-slate-500">榜单还没有数据</div>
        )}
      </div>
    </div>
  );
}
