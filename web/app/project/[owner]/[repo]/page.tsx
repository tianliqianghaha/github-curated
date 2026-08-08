import Link from 'next/link';
import { notFound } from 'next/navigation';
import { formatCount, relativeTime } from '@/lib/format';
import {
  DetailActions, GrowthChart, ReadmePreview, ScoreRadar, SimilarProjects,
} from '@/components/ProjectDetailParts';
import { safeGet } from '@/lib/api';
import type { ProjectDetail } from '@/lib/types';

export const revalidate = 300;

const SETUP_STARS: Record<number, string> = {
  1: '⭐ 极简', 2: '⭐⭐ 简单', 3: '⭐⭐⭐ 中等', 4: '⭐⭐⭐⭐ 偏复杂', 5: '⭐⭐⭐⭐⭐ 复杂',
};
const OPS_STARS: Record<number, string> = {
  1: '⭐ 极低', 2: '⭐⭐ 低', 3: '⭐⭐⭐ 中等', 4: '⭐⭐⭐⭐ 较高', 5: '⭐⭐⭐⭐⭐ 高',
};
const TEAM_LABEL: Record<string, string> = {
  solo: '个人也扛得住', 'small-team': '小团队友好', any: '不限团队规模',
};
const GENERATED_BY_LABEL: Record<string, string> = {
  rule: '规则提取', llm: 'LLM 标注', hybrid: '规则 + LLM', manual: '人工校准', none: '未生成',
};

export async function generateMetadata({ params }: { params: { owner: string; repo: string } }) {
  const project = await safeGet<ProjectDetail>(`/v1/projects/${params.owner}/${params.repo}`, 300);
  if (!project) return { title: '项目未找到' };
  return {
    title: `${project.full_name} · GitHub 精品项目严选`,
    description: project.capability_summary ?? project.description ?? undefined,
  };
}

export default async function ProjectPage({ params }: { params: { owner: string; repo: string } }) {
  const fullName = `${params.owner}/${params.repo}`;
  const project = await safeGet<ProjectDetail>(`/v1/projects/${fullName}`, 300);
  if (!project) notFound();

  const display = project.display;

  return (
    <div className="mx-auto max-w-3xl space-y-4 pb-24">
      <Link href="/explore" className="text-sm text-slate-500 hover:text-accent">← 返回列表</Link>

      <header className="card">
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <h1 className="break-all font-mono text-xl font-semibold text-white">{project.full_name}</h1>
            {(display.short_desc ?? project.description) && (
              <p className="mt-1.5 text-sm text-slate-400">{display.short_desc ?? project.description}</p>
            )}
          </div>
          <div className="shrink-0 text-right">
            <div className="font-mono text-lg text-amber-400">⭐ {project.stars.toLocaleString()}</div>
            <div className="font-mono text-sm text-slate-500">{project.total_score} 分</div>
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 font-mono text-xs text-slate-500">
          {project.language && <span className="text-slate-300">{project.language}</span>}
          {project.license && <span>{project.license}</span>}
          {project.is_ai_related && (
            <span className="chip-accent">🤖 AI{project.ai_category ? `/${project.ai_category}` : ''}</span>
          )}
          <span className="chip">{project.repo_kind}</span>
          <span>👥 {project.contributors_count.toLocaleString()} contributors</span>
          {display.featured && <span className="chip-accent">⭐ 编辑精选</span>}
        </div>
      </header>

      {/* 它能帮你做什么 —— 9.6 的核心卡片 */}
      <section className="card border-accent/30">
        <h2 className="mb-2 text-sm font-medium text-slate-300">它能帮你做什么</h2>
        <p className="text-[15px] leading-relaxed text-slate-200">
          {project.capability_summary ?? display.long_desc ?? project.description ?? '暂无能力摘要'}
        </p>

        {project.capability_tags.length > 0 && (
          <div className="mt-3">
            <span className="text-xs text-slate-500">能力：</span>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {project.capability_tags.map((tag) => (
                <Link key={tag} href={`/explore?capability_tags=${encodeURIComponent(tag)}`} className="chip hover:border-accent/50">
                  {tag}
                </Link>
              ))}
            </div>
          </div>
        )}

        {project.use_cases.length > 0 && (
          <div className="mt-2.5">
            <span className="text-xs text-slate-500">场景：</span>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {project.use_cases.map((useCase) => (
                <Link key={useCase} href={`/explore?use_cases=${encodeURIComponent(useCase)}`} className="chip hover:border-accent/50">
                  {useCase}
                </Link>
              ))}
            </div>
          </div>
        )}

        {project.tech_stack_tags.length > 0 && (
          <div className="mt-2.5">
            <span className="text-xs text-slate-500">技术栈：</span>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {project.tech_stack_tags.map((tag) => (
                <span key={tag} className="chip">{tag}</span>
              ))}
            </div>
          </div>
        )}

        <div className="mt-3 grid grid-cols-1 gap-1.5 border-t border-ink-line pt-3 text-xs text-slate-400 sm:grid-cols-3">
          <span>适合：{TEAM_LABEL[project.team_fit] ?? project.team_fit}</span>
          <span>上手：{SETUP_STARS[project.setup_complexity] ?? '未知'}</span>
          <span>运维：{OPS_STARS[project.ops_burden] ?? '未知'}</span>
        </div>

        <p className="mt-2 text-[11px] text-slate-600">
          能力画像来源：{GENERATED_BY_LABEL[project.capability_meta.generated_by] ?? project.capability_meta.generated_by}
          {project.capability_meta.reviewed && ' · 已人工审核'}
          {' · 置信度 '}{(project.capability_meta.confidence * 100).toFixed(0)}%
        </p>
      </section>

      <DetailActions project={project} />

      <ScoreRadar repoId={project.repo_id} />

      <GrowthChart repoId={project.repo_id} />

      <section className="card">
        <h2 className="mb-3 text-sm font-medium text-slate-300">基本信息</h2>
        <dl className="grid grid-cols-1 gap-x-6 gap-y-2 font-mono text-xs text-slate-400 sm:grid-cols-2">
          <div className="flex justify-between"><dt className="text-slate-500">创建时间</dt><dd>{project.created_at?.slice(0, 10) ?? '未知'}</dd></div>
          <div className="flex justify-between"><dt className="text-slate-500">最近提交</dt><dd>{project.last_commit_at?.slice(0, 10) ?? '未知'} ({relativeTime(project.last_commit_at)})</dd></div>
          <div className="flex justify-between"><dt className="text-slate-500">最新 Release</dt><dd>{project.latest_release_at?.slice(0, 10) ?? '无'}</dd></div>
          <div className="flex justify-between"><dt className="text-slate-500">Release 总数</dt><dd>{project.release_count}</dd></div>
          <div className="flex justify-between"><dt className="text-slate-500">Forks</dt><dd>{formatCount(project.forks)}</dd></div>
          <div className="flex justify-between"><dt className="text-slate-500">Watchers</dt><dd>{formatCount(project.watchers)}</dd></div>
          <div className="flex justify-between"><dt className="text-slate-500">被依赖仓库</dt><dd>{project.depended_on_by_count.toLocaleString()}</dd></div>
          <div className="flex justify-between"><dt className="text-slate-500">未关闭 Issue</dt><dd>{formatCount(project.open_issues_count)}</dd></div>
          <div className="flex justify-between"><dt className="text-slate-500">30天提交</dt><dd>{project.commit_count_30d}</dd></div>
          <div className="flex justify-between"><dt className="text-slate-500">90天提交</dt><dd>{project.commit_count_90d}</dd></div>
          <div className="flex justify-between"><dt className="text-slate-500">90天 Issue / 已回应</dt><dd>{project.issues_created_90d} / {project.issues_responded_90d}</dd></div>
          <div className="flex justify-between"><dt className="text-slate-500">入选时间</dt><dd>{project.first_qualified_at?.slice(0, 10) ?? '未知'}</dd></div>
        </dl>

        <div className="mt-3 flex flex-wrap gap-3 border-t border-ink-line pt-3 text-xs text-slate-500">
          <span>README {project.readme_length.toLocaleString()} 字</span>
          <span>{project.readme_has_usage ? '✅' : '❌'} 使用说明</span>
          <span>{project.readme_has_code_examples ? '✅' : '❌'} 代码示例</span>
          <span>{project.readme_has_api_or_config ? '✅' : '❌'} API/配置说明</span>
        </div>
      </section>

      <ReadmePreview repoId={project.repo_id} />

      <SimilarProjects repoId={project.repo_id} />

      {project.topics.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {project.topics.map((topic) => (
            <span key={topic} className="chip">#{topic}</span>
          ))}
        </div>
      )}
    </div>
  );
}
