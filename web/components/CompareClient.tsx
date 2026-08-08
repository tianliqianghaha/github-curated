/** 对比页（需求文档 9.7）。 */
'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { api } from '@/lib/api';
import { useAppStore } from '@/lib/store';
import type { CompareResponse } from '@/lib/types';

export function CompareClient() {
  const store = useAppStore();
  const [data, setData] = useState<CompareResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mounted, setMounted] = useState(false);

  useEffect(() => setMounted(true), []);

  const repoIds = store.compareList.map((item) => item.repo_id);
  const key = repoIds.join(',');

  const runCompare = useCallback(async () => {
    if (repoIds.length < 2) return;
    setLoading(true);
    setError(null);
    try {
      const response = await api.post<CompareResponse>('/v1/compare', {
        repo_ids: repoIds,
        intent: store.lastIntent ?? undefined,
        session_id: store.sessionId ?? undefined,
      });
      setData(response);
    } catch (err) {
      setError(err instanceof Error ? err.message : '对比失败');
    } finally {
      setLoading(false);
    }
    // repoIds 每次渲染是新数组，用拼接后的 key 做依赖
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  useEffect(() => {
    if (mounted && repoIds.length >= 2) void runCompare();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mounted, key, runCompare]);

  if (!mounted) return <div className="card animate-pulse text-slate-600">加载中…</div>;

  if (repoIds.length < 2) {
    return (
      <div className="card text-center">
        <p className="text-slate-400">至少选 2 个项目才能对比</p>
        <p className="mt-2 text-sm text-slate-500">
          当前已选 {repoIds.length} 个。在列表页或匹配结果页点「加入对比」。
        </p>
        <div className="mt-4 flex justify-center gap-2">
          <Link href="/explore" className="btn-ghost">去筛选浏览</Link>
          <Link href="/" className="btn-primary">让 AI 帮我找</Link>
        </div>
      </div>
    );
  }

  return (
    <div className="pb-28">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h1 className="text-2xl font-bold text-white">📋 项目对比</h1>
        <button type="button" onClick={() => void runCompare()} disabled={loading} className="btn-ghost">
          {loading ? '分析中…' : '重新分析'}
        </button>
      </div>

      {store.lastIntent ? (
        <p className="mt-1.5 text-sm text-slate-500">
          基于需求：{String((store.lastIntent as { domain?: string }).domain ?? '')}
          {' '}
          {((store.lastIntent as { capabilities_needed?: string[] }).capabilities_needed ?? [])
            .slice(0, 4)
            .join(' / ')}
        </p>
      ) : (
        <p className="mt-1.5 text-sm text-slate-500">
          没有关联需求上下文，对比会按通用维度进行。先用 AI 匹配再对比，建议会更贴合你的场景。
        </p>
      )}

      {loading && !data && <div className="card mt-5 animate-pulse text-slate-600">正在生成对比分析…</div>}

      {error && (
        <div className="card mt-5 border-red-900/50 bg-red-950/20 text-sm text-red-300">
          对比失败：{error}
        </div>
      )}

      {data && (
        <>
          <div className="card mt-5 overflow-x-auto p-0">
            <table className="w-full min-w-[640px] text-left text-sm">
              <thead>
                <tr className="border-b border-ink-line">
                  <th className="sticky left-0 bg-ink-soft px-3 py-2.5 text-xs uppercase text-slate-500">维度</th>
                  {data.projects.map((project) => (
                    <th key={project.repo_id} className="px-3 py-2.5">
                      <Link href={`/project/${project.full_name}`} className="font-mono text-sm text-white hover:text-accent">
                        {String(project.full_name).split('/')[1]}
                      </Link>
                      <p className="font-mono text-[11px] font-normal text-slate-600">
                        {String(project.full_name).split('/')[0]}
                      </p>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.dimensions.map((dimension) => (
                  <tr key={dimension} className="border-b border-ink-line/60">
                    <th className="sticky left-0 bg-ink-soft px-3 py-2.5 text-xs font-normal text-slate-500">
                      {dimension}
                    </th>
                    {data.projects.map((project) => {
                      const value = project[dimension];
                      return (
                        <td key={project.repo_id} className="px-3 py-2.5 text-slate-300">
                          {dimension === '社区活跃度' && typeof value === 'number'
                            ? '⭐'.repeat(Math.max(1, Math.min(5, value)))
                            : String(value ?? '—')}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="card mt-4 border-accent/30">
            <h2 className="mb-1.5 text-sm font-medium text-slate-300">💡 选型建议</h2>
            <p className="text-[15px] leading-relaxed text-slate-200">{data.recommendation}</p>
            <p className="mt-2 text-[11px] text-slate-600">
              {data.generated_by === 'llm' ? '由 LLM 生成' : '由规则模板生成（未启用 LLM）'}
            </p>
          </div>

          <div className="mt-4 flex flex-wrap gap-2">
            {data.projects.map((project) => (
              <Link key={project.repo_id} href={`/project/${project.full_name}`} className="btn-ghost">
                看 {String(project.full_name).split('/')[1]} 详情
              </Link>
            ))}
            <button type="button" onClick={() => store.clearCompare()} className="btn-ghost">清空对比</button>
          </div>
        </>
      )}
    </div>
  );
}
