/** 项目卡片：/explore、AI 专区、排行榜共用（需求文档 9.5 卡片视图）。 */
'use client';

import Link from 'next/link';
import { useState } from 'react';
import { formatCount, projectHref, relativeTime, RISK_LABEL, SETUP_LABEL } from '@/lib/format';
import { useAppStore, MAX_COMPARE } from '@/lib/store';
import type { Project } from '@/lib/types';

export function ProjectCard({ project, rank }: { project: Project; rank?: number }) {
  const { addToCompare, removeFromCompare, isInCompare } = useAppStore();
  const [notice, setNotice] = useState('');
  const inCompare = isInCompare(project.repo_id);

  const toggleCompare = () => {
    if (inCompare) {
      removeFromCompare(project.repo_id);
      return;
    }
    const ok = addToCompare({ repo_id: project.repo_id, full_name: project.full_name });
    if (!ok) {
      setNotice(`最多对比 ${MAX_COMPARE} 个`);
      setTimeout(() => setNotice(''), 2200);
    }
  };

  return (
    <article className="card card-hover">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            {rank !== undefined && (
              <span className="font-mono text-xs text-slate-600">#{rank}</span>
            )}
            <Link
              href={projectHref(project.full_name)}
              className="truncate font-mono text-[15px] font-medium text-white hover:text-accent"
            >
              {project.full_name}
            </Link>
          </div>
          {project.description && (
            <p className="mt-1.5 line-clamp-2 text-sm text-slate-400">{project.description}</p>
          )}
        </div>
        <div className="shrink-0 text-right">
          <div className="font-mono text-sm text-amber-400">⭐ {formatCount(project.stars)}</div>
          <div className="mt-0.5 font-mono text-xs text-slate-500">{project.total_score} 分</div>
        </div>
      </div>

      {/* 它能帮你做什么 —— 这是本站与热度榜的核心区别 */}
      {project.capability_summary && project.capability_summary !== project.description && (
        <p className="mt-3 border-l-2 border-accent/40 pl-3 text-sm text-slate-300">
          {project.capability_summary}
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 font-mono text-xs text-slate-500">
        {project.language && <span className="text-slate-400">{project.language}</span>}
        {project.license && <span>{project.license}</span>}
        {project.is_ai_related && (
          <span className="chip-accent">🤖 AI{project.ai_category ? `/${project.ai_category}` : ''}</span>
        )}
        {project.repo_kind !== 'software' && <span className="chip">{project.repo_kind}</span>}
        <span>👥 {formatCount(project.contributors_count)}</span>
        {project.depended_on_by_count > 0 && (
          <span>🔗 被 {formatCount(project.depended_on_by_count)} 仓库依赖</span>
        )}
        {project.star_gain_30d > 0 && <span className="text-emerald-500">30天 +{formatCount(project.star_gain_30d)}</span>}
        <span>⚙️ 上手{SETUP_LABEL[project.setup_complexity] ?? '中等'}</span>
        <span>🕐 {relativeTime(project.last_commit_at)}</span>
      </div>

      {project.capability_tags.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {project.capability_tags.slice(0, 6).map((tag) => (
            <Link key={tag} href={`/explore?capability_tags=${encodeURIComponent(tag)}`} className="chip hover:border-accent/50">
              {tag}
            </Link>
          ))}
        </div>
      )}

      {project.risk_flags.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {project.risk_flags.map((flag) => (
            <span key={flag} className="rounded-md bg-amber-950/40 px-2 py-0.5 font-mono text-[11px] text-amber-400">
              ⚠️ {RISK_LABEL[flag] ?? flag}
            </span>
          ))}
        </div>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Link href={projectHref(project.full_name)} className="btn-ghost">查看详情</Link>
        <button type="button" onClick={toggleCompare} className={inCompare ? 'btn-primary' : 'btn-ghost'}>
          {inCompare ? '✓ 已加入对比' : '加入对比'}
        </button>
        <a href={project.url} target="_blank" rel="noreferrer" className="btn-ghost">GitHub ↗</a>
        {notice && <span className="text-xs text-amber-400">{notice}</span>}
      </div>
    </article>
  );
}

/** 表格视图的一行（9.5 视图切换）。 */
export function ProjectRow({ project }: { project: Project }) {
  return (
    <tr className="border-b border-ink-line hover:bg-ink-soft/60">
      <td className="px-3 py-2.5">
        <Link href={projectHref(project.full_name)} className="font-mono text-sm text-white hover:text-accent">
          {project.full_name}
        </Link>
        {project.capability_summary && (
          <p className="mt-0.5 line-clamp-1 text-xs text-slate-500">{project.capability_summary}</p>
        )}
      </td>
      <td className="px-3 py-2.5 text-right font-mono text-xs text-amber-400">{formatCount(project.stars)}</td>
      <td className="px-3 py-2.5 text-right font-mono text-xs">{project.total_score}</td>
      <td className="px-3 py-2.5 text-right font-mono text-xs text-slate-400">
        {formatCount(project.depended_on_by_count)}
      </td>
      <td className="px-3 py-2.5 text-xs text-slate-400">{project.language ?? '—'}</td>
      <td className="px-3 py-2.5 text-xs text-slate-400">{project.license ?? '—'}</td>
      <td className="px-3 py-2.5 text-center font-mono text-xs">{project.setup_complexity}</td>
      <td className="px-3 py-2.5 text-xs text-slate-500">{relativeTime(project.last_commit_at)}</td>
    </tr>
  );
}
