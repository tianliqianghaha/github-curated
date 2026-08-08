import Link from 'next/link';
import { ProjectCard } from '@/components/ProjectCard';
import { safeGet } from '@/lib/api';
import type { AiOverview } from '@/lib/types';

export const metadata = { title: 'AI 项目专区 · GitHub 精品项目严选' };
export const revalidate = 300;

export default async function AiPage() {
  const overview = await safeGet<AiOverview>('/v1/ai/overview', 300);

  if (!overview || overview.total === 0) {
    return (
      <div className="card text-center">
        <h1 className="text-xl font-bold text-white">🤖 AI 项目专区</h1>
        <p className="mt-3 text-slate-500">AI 项目池还是空的，等采集和分类任务跑完再来。</p>
        <Link href="/explore" className="btn-ghost mt-4">浏览全部项目</Link>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl pb-24">
      <h1 className="text-2xl font-bold text-white">
        🤖 AI 项目专区 · <span className="font-mono text-accent">{overview.total.toLocaleString()}</span> 个项目
      </h1>
      <p className="mt-1.5 text-sm text-slate-500">
        AI 相关性由五路信号（topic / 仓库名 / 依赖 / 描述 / 所属组织）投票判定，至少命中两路才算，
        避免"名字里有 ml 就当 AI 项目"的误判。
      </p>

      <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        {overview.categories.map((category) => (
          <Link
            key={category.slug}
            href={`/explore?is_ai_related=true&ai_category=${category.slug}`}
            className="card card-hover text-center"
          >
            <div className="text-sm font-medium text-white">{category.name}</div>
            <div className="mt-1 font-mono text-lg text-accent">{category.count}</div>
          </Link>
        ))}
      </div>

      {overview.trending.length > 0 && (
        <section className="mt-8">
          <h2 className="mb-3 text-sm font-medium text-slate-300">🔥 AI 项目 30天增长 Top 5</h2>
          <div className="space-y-3">
            {overview.trending.map((project) => (
              <ProjectCard key={project.repo_id} project={project} />
            ))}
          </div>
        </section>
      )}

      <div className="card mt-8 border-accent/30 text-center">
        <p className="text-sm text-slate-300">💡 想搭一个 AI 应用？直接描述需求，AI 帮你选</p>
        <Link href="/match?scenario=ai-app" className="btn-primary mt-3">AI 专属匹配入口 →</Link>
      </div>
    </div>
  );
}
