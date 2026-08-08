import Link from 'next/link';
import { ProjectCard } from '@/components/ProjectCard';
import { safeGet } from '@/lib/api';
import type { ExploreResponse } from '@/lib/types';

export const metadata = { title: '清单与教程专区 · GitHub 精品项目严选' };
export const revalidate = 600;

const KINDS = [
  { key: 'list', label: '📋 精选清单', desc: 'awesome / curated 类资源汇总' },
  { key: 'tutorial', label: '📚 教程与路线图', desc: '入门教程、学习路线、面试题' },
  { key: 'docs', label: '📖 文档与手册', desc: '技术文档、电子书、参考手册' },
];

export default async function ListsPage({ searchParams }: { searchParams: { kind?: string } }) {
  const kind = KINDS.some((k) => k.key === searchParams.kind) ? searchParams.kind! : 'list';
  const active = KINDS.find((k) => k.key === kind)!;
  const data = await safeGet<ExploreResponse>(
    `/v1/explore?repo_kind=${kind}&sort=total_score&per_page=20`,
    600,
  );

  return (
    <div className="mx-auto max-w-3xl pb-24">
      <h1 className="text-2xl font-bold text-white">清单与教程专区</h1>
      <p className="mt-1.5 text-sm text-slate-500">
        这类项目不是"能跑的软件"，而是学习和发现资源，所以单独分区，避免和选型清单混在一起。
      </p>

      <div className="mt-5 flex flex-wrap gap-1.5">
        {KINDS.map((item) => (
          <Link
            key={item.key}
            href={`/lists?kind=${item.key}`}
            className={`rounded-md border px-2.5 py-1.5 text-xs transition-colors ${
              item.key === kind
                ? 'border-accent bg-accent-soft text-accent'
                : 'border-ink-line text-slate-400 hover:border-slate-600'
            }`}
          >
            {item.label}
          </Link>
        ))}
      </div>
      <p className="mt-2 text-xs text-slate-600">{active.desc}</p>

      <div className="mt-5 space-y-3">
        {data?.results.length ? (
          data.results.map((project) => <ProjectCard key={project.repo_id} project={project} />)
        ) : (
          <div className="card text-center text-slate-500">这个分区还没有项目</div>
        )}
      </div>

      {data && data.total > data.results.length && (
        <Link href={`/explore?repo_kind=${kind}`} className="btn-ghost mt-4">
          查看全部 {data.total} 个 →
        </Link>
      )}
    </div>
  );
}
