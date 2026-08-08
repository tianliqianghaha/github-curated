/** 手动筛选浏览页（需求文档 9.5 / 7.2 / 7.3）。 */
'use client';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { ProjectCard, ProjectRow } from '@/components/ProjectCard';
import { api } from '@/lib/api';
import { useAppStore } from '@/lib/store';
import type { ExploreResponse, FacetsResponse } from '@/lib/types';

const SORTS = [
  { key: 'total_score', label: '综合评分' },
  { key: 'stars', label: 'Stars' },
  { key: 'depended', label: '被依赖' },
  { key: 'growth', label: '30天增长' },
  { key: 'recent', label: '最近活跃' },
  { key: 'setup', label: '上手难度' },
];
const REPO_KINDS = [
  { key: 'software', label: '软件' },
  { key: 'list', label: '清单' },
  { key: 'tutorial', label: '教程' },
  { key: 'docs', label: '文档' },
  { key: 'config', label: '配置' },
  { key: 'dataset', label: '数据集' },
];
const ACTIVE_WINDOWS = [
  { key: '7', label: '7天内' },
  { key: '30', label: '30天内' },
  { key: '90', label: '90天内' },
  { key: '365', label: '365天内' },
];
const COMPLEXITY_GROUPS = [
  { keys: '1,2', label: '简单(1-2)' },
  { keys: '3', label: '中等(3)' },
  { keys: '4,5', label: '复杂(4-5)' },
];

type Filters = Record<string, string>;

function CheckboxGroup({ label, options, selected, onChange }: {
  label: string;
  options: { key: string; label: string; count?: number }[];
  selected: string[];
  onChange: (values: string[]) => void;
}) {
  return (
    <div>
      <span className="label">{label}</span>
      <div className="flex flex-wrap gap-1.5">
        {options.map((option) => {
          const active = selected.includes(option.key);
          return (
            <button
              key={option.key}
              type="button"
              onClick={() =>
                onChange(active ? selected.filter((v) => v !== option.key) : [...selected, option.key])
              }
              className={`rounded-md border px-2 py-1 text-xs transition-colors ${
                active
                  ? 'border-accent bg-accent-soft text-accent'
                  : 'border-ink-line text-slate-400 hover:border-slate-600'
              }`}
            >
              {option.label}
              {option.count !== undefined && <span className="ml-1 text-slate-600">{option.count}</span>}
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function ExploreClient() {
  const params = useSearchParams();
  const router = useRouter();
  const store = useAppStore();

  const [data, setData] = useState<ExploreResponse | null>(null);
  const [facets, setFacets] = useState<FacetsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<'card' | 'table'>('card');
  const [panelOpen, setPanelOpen] = useState(true);
  const [keyword, setKeyword] = useState(params.get('q') ?? '');

  // URL 是筛选状态的唯一来源：这样条件可分享、可前进后退
  const filters: Filters = useMemo(() => {
    const result: Filters = {};
    params.forEach((value, key) => {
      if (value) result[key] = value;
    });
    return result;
  }, [params]);

  const listValue = (key: string): string[] =>
    filters[key] ? filters[key].split(',').filter(Boolean) : [];

  const updateFilters = useCallback(
    (changes: Record<string, string | string[] | undefined>) => {
      const next = new URLSearchParams(params.toString());
      for (const [key, value] of Object.entries(changes)) {
        const serialized = Array.isArray(value) ? value.join(',') : value;
        if (!serialized) next.delete(key);
        else next.set(key, serialized);
      }
      next.delete('page'); // 改条件后回到第一页，否则可能停在不存在的页码
      router.push(`/explore?${next.toString()}`);
    },
    [params, router],
  );

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    const search = new URLSearchParams(params.toString());
    if (!search.has('per_page')) search.set('per_page', '20');

    api
      .get<ExploreResponse>(`/v1/explore?${search.toString()}`)
      .then((response) => { if (!cancelled) setData(response); })
      .catch((err) => { if (!cancelled) setError(err instanceof Error ? err.message : '加载失败'); })
      .finally(() => { if (!cancelled) setLoading(false); });

    return () => { cancelled = true; };
  }, [params]);

  useEffect(() => {
    api.get<FacetsResponse>('/v1/explore/facets').then(setFacets).catch(() => setFacets(null));
  }, []);

  /** 「🤖 帮我精选」：筛选条件 → intent → 跳匹配页（9.10）*/
  const askAi = async () => {
    try {
      const response = await api.post<{ intent: Record<string, unknown> }>(
        '/v1/intent/from-filters',
        { filters },
      );
      store.setLastIntent(response.intent);
      const summary = keyword || Object.values(filters).slice(0, 3).join(' ') || '按当前筛选条件精选';
      router.push(`/match?q=${encodeURIComponent(summary)}`);
    } catch {
      router.push('/match');
    }
  };

  const gotoPage = (page: number) => {
    const next = new URLSearchParams(params.toString());
    next.set('page', String(page));
    router.push(`/explore?${next.toString()}`);
  };

  const currentPage = Number(filters.page ?? 1);
  const activeFilterCount = Object.keys(filters).filter(
    (k) => !['page', 'per_page', 'sort', 'order'].includes(k),
  ).length;

  return (
    <div className="pb-24">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="flex min-w-[240px] flex-1 gap-2">
          <input
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            onKeyDown={(event) => { if (event.key === 'Enter') updateFilters({ q: keyword }); }}
            placeholder="关键词搜索项目名 / 能力 / 场景…"
            className="input"
          />
          <button type="button" onClick={() => updateFilters({ q: keyword })} className="btn-ghost shrink-0">
            搜索
          </button>
        </div>
        <button type="button" onClick={askAi} className="btn-primary shrink-0">🤖 帮我精选</button>
      </div>

      <div className="flex flex-col gap-5 lg:flex-row">
        <aside className={`shrink-0 lg:w-72 ${panelOpen ? '' : 'lg:w-auto'}`}>
          <button
            type="button"
            onClick={() => setPanelOpen(!panelOpen)}
            className="btn-ghost mb-3 w-full lg:w-auto"
          >
            {panelOpen ? '◀ 收起筛选' : '▶ 展开筛选'}
            {activeFilterCount > 0 && <span className="chip-accent ml-1">{activeFilterCount}</span>}
          </button>

          {panelOpen && (
            <div className="card space-y-4">
              <CheckboxGroup
                label="项目类型"
                options={REPO_KINDS}
                selected={listValue('repo_kind')}
                onChange={(values) => updateFilters({ repo_kind: values })}
              />

              <div>
                <span className="label">AI 相关</span>
                <div className="flex gap-1.5">
                  {[
                    { key: '', label: '全部' },
                    { key: 'true', label: '仅 AI' },
                    { key: 'false', label: '排除 AI' },
                  ].map((option) => (
                    <button
                      key={option.label}
                      type="button"
                      onClick={() => updateFilters({ is_ai_related: option.key || undefined })}
                      className={`rounded-md border px-2 py-1 text-xs ${
                        (filters.is_ai_related ?? '') === option.key
                          ? 'border-accent bg-accent-soft text-accent'
                          : 'border-ink-line text-slate-400 hover:border-slate-600'
                      }`}
                    >
                      {option.label}
                    </button>
                  ))}
                </div>
              </div>

              {filters.is_ai_related === 'true' && facets?.ai_categories && (
                <CheckboxGroup
                  label="AI 分类"
                  options={facets.ai_categories.map((f) => ({ key: f.value, label: f.value, count: f.count }))}
                  selected={listValue('ai_category')}
                  onChange={(values) => updateFilters({ ai_category: values })}
                />
              )}

              {facets?.languages && (
                <CheckboxGroup
                  label="编程语言"
                  options={facets.languages.slice(0, 14).map((f) => ({ key: f.value, label: f.value, count: f.count }))}
                  selected={listValue('language')}
                  onChange={(values) => updateFilters({ language: values })}
                />
              )}

              {facets?.licenses && (
                <CheckboxGroup
                  label="License"
                  options={facets.licenses.slice(0, 10).map((f) => ({ key: f.value, label: f.value, count: f.count }))}
                  selected={listValue('license')}
                  onChange={(values) => updateFilters({ license: values })}
                />
              )}

              <div className="grid grid-cols-2 gap-2">
                <div>
                  <span className="label">最少 Stars</span>
                  <input
                    type="number"
                    min={0}
                    value={filters.min_stars ?? ''}
                    onChange={(event) => updateFilters({ min_stars: event.target.value })}
                    placeholder="1000"
                    className="input"
                  />
                </div>
                <div>
                  <span className="label">最少被依赖</span>
                  <input
                    type="number"
                    min={0}
                    value={filters.min_depended ?? ''}
                    onChange={(event) => updateFilters({ min_depended: event.target.value })}
                    placeholder="0"
                    className="input"
                  />
                </div>
                <div>
                  <span className="label">最低评分</span>
                  <input
                    type="number"
                    min={0}
                    max={100}
                    value={filters.min_score ?? ''}
                    onChange={(event) => updateFilters({ min_score: event.target.value })}
                    placeholder="82"
                    className="input"
                  />
                </div>
                <div>
                  <span className="label">最少 Contributors</span>
                  <input
                    type="number"
                    min={0}
                    value={filters.min_contributors ?? ''}
                    onChange={(event) => updateFilters({ min_contributors: event.target.value })}
                    placeholder="2"
                    className="input"
                  />
                </div>
              </div>

              <div>
                <span className="label">上手难度</span>
                <div className="flex flex-wrap gap-1.5">
                  {COMPLEXITY_GROUPS.map((group) => {
                    const current = listValue('setup_complexity');
                    const groupKeys = group.keys.split(',');
                    const active = groupKeys.every((k) => current.includes(k));
                    return (
                      <button
                        key={group.keys}
                        type="button"
                        onClick={() => {
                          const next = active
                            ? current.filter((k) => !groupKeys.includes(k))
                            : Array.from(new Set([...current, ...groupKeys]));
                          updateFilters({ setup_complexity: next });
                        }}
                        className={`rounded-md border px-2 py-1 text-xs ${
                          active ? 'border-accent bg-accent-soft text-accent' : 'border-ink-line text-slate-400 hover:border-slate-600'
                        }`}
                      >
                        {group.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              <CheckboxGroup
                label="团队适配"
                options={[
                  { key: 'solo', label: 'solo' },
                  { key: 'small-team', label: 'small-team' },
                  { key: 'any', label: 'any' },
                ]}
                selected={listValue('team_fit')}
                onChange={(values) => updateFilters({ team_fit: values })}
              />

              {facets?.capability_tags && (
                <CheckboxGroup
                  label="能力标签"
                  options={facets.capability_tags.slice(0, 20).map((f) => ({ key: f.value, label: f.value, count: f.count }))}
                  selected={listValue('capability_tags')}
                  onChange={(values) => updateFilters({ capability_tags: values })}
                />
              )}

              {facets?.use_cases && (
                <CheckboxGroup
                  label="适用场景"
                  options={facets.use_cases.slice(0, 16).map((f) => ({ key: f.value, label: f.value, count: f.count }))}
                  selected={listValue('use_cases')}
                  onChange={(values) => updateFilters({ use_cases: values })}
                />
              )}

              <div>
                <span className="label">最近活跃</span>
                <div className="flex flex-wrap gap-1.5">
                  {ACTIVE_WINDOWS.map((window) => (
                    <button
                      key={window.key}
                      type="button"
                      onClick={() =>
                        updateFilters({
                          active_within_days: filters.active_within_days === window.key ? undefined : window.key,
                        })
                      }
                      className={`rounded-md border px-2 py-1 text-xs ${
                        filters.active_within_days === window.key
                          ? 'border-accent bg-accent-soft text-accent'
                          : 'border-ink-line text-slate-400 hover:border-slate-600'
                      }`}
                    >
                      {window.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-2 border-t border-ink-line pt-3">
                <label className="flex items-center gap-2 text-xs text-slate-400">
                  <input
                    type="checkbox"
                    checked={filters.hide_risky === 'true'}
                    onChange={(event) => updateFilters({ hide_risky: event.target.checked ? 'true' : undefined })}
                    className="accent-accent"
                  />
                  ⚠️ 隐藏有风险标记的项目
                </label>
                <label className="flex items-center gap-2 text-xs text-slate-400">
                  <input
                    type="checkbox"
                    checked={filters.featured_only === 'true'}
                    onChange={(event) => updateFilters({ featured_only: event.target.checked ? 'true' : undefined })}
                    className="accent-accent"
                  />
                  ⭐ 仅看编辑精选
                </label>
                <label className="flex items-center gap-2 text-xs text-slate-400">
                  <input
                    type="checkbox"
                    checked={filters.license_permissive === 'true'}
                    onChange={(event) => updateFilters({ license_permissive: event.target.checked ? 'true' : undefined })}
                    className="accent-accent"
                  />
                  📄 仅宽松 License（商用友好）
                </label>
              </div>

              <button type="button" onClick={() => router.push('/explore')} className="btn-ghost w-full">
                重置筛选
              </button>
            </div>
          )}
        </aside>

        <div className="min-w-0 flex-1">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm text-slate-400">
              {loading ? '加载中…' : `结果：${(data?.total ?? 0).toLocaleString()} 个项目`}
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex gap-1">
                {SORTS.map((sort) => (
                  <button
                    key={sort.key}
                    type="button"
                    onClick={() => updateFilters({ sort: sort.key })}
                    className={`rounded-md px-2 py-1 text-xs ${
                      (filters.sort ?? 'total_score') === sort.key
                        ? 'bg-accent-soft text-accent'
                        : 'text-slate-500 hover:text-slate-300'
                    }`}
                  >
                    {sort.label}
                  </button>
                ))}
              </div>
              <div className="flex gap-1 border-l border-ink-line pl-2">
                <button
                  type="button"
                  onClick={() => setView('card')}
                  className={`rounded-md px-2 py-1 text-xs ${view === 'card' ? 'bg-accent-soft text-accent' : 'text-slate-500'}`}
                >
                  卡片
                </button>
                <button
                  type="button"
                  onClick={() => setView('table')}
                  className={`rounded-md px-2 py-1 text-xs ${view === 'table' ? 'bg-accent-soft text-accent' : 'text-slate-500'}`}
                >
                  表格
                </button>
              </div>
            </div>
          </div>

          {error && (
            <div className="card border-red-900/50 bg-red-950/20 text-sm text-red-300">加载失败：{error}</div>
          )}

          {!error && !loading && data?.results.length === 0 && (
            <div className="card text-center">
              <p className="text-slate-400">没有符合条件的项目</p>
              <p className="mt-2 text-sm text-slate-500">试试减少筛选条件，或让 AI 帮你精选</p>
              <div className="mt-4 flex justify-center gap-2">
                <button type="button" onClick={() => router.push('/explore')} className="btn-ghost">重置筛选</button>
                <button type="button" onClick={askAi} className="btn-primary">🤖 帮我精选</button>
              </div>
            </div>
          )}

          {data && data.results.length > 0 && view === 'card' && (
            <div className="space-y-3">
              {data.results.map((project) => (
                <ProjectCard key={project.repo_id} project={project} />
              ))}
            </div>
          )}

          {data && data.results.length > 0 && view === 'table' && (
            <div className="card overflow-x-auto p-0">
              <table className="w-full text-left">
                <thead className="border-b border-ink-line text-xs uppercase text-slate-500">
                  <tr>
                    <th className="px-3 py-2.5">项目</th>
                    <th className="px-3 py-2.5 text-right">Stars</th>
                    <th className="px-3 py-2.5 text-right">评分</th>
                    <th className="px-3 py-2.5 text-right">被依赖</th>
                    <th className="px-3 py-2.5">语言</th>
                    <th className="px-3 py-2.5">License</th>
                    <th className="px-3 py-2.5 text-center">上手</th>
                    <th className="px-3 py-2.5">活跃</th>
                  </tr>
                </thead>
                <tbody>
                  {data.results.map((project) => (
                    <ProjectRow key={project.repo_id} project={project} />
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {data && data.total_pages > 1 && (
            <nav className="mt-5 flex flex-wrap items-center justify-center gap-1.5">
              <button
                type="button"
                onClick={() => gotoPage(currentPage - 1)}
                disabled={currentPage <= 1}
                className="btn-ghost"
              >
                上一页
              </button>
              <span className="px-3 font-mono text-xs text-slate-500">
                {currentPage} / {data.total_pages}
              </span>
              <button
                type="button"
                onClick={() => gotoPage(currentPage + 1)}
                disabled={currentPage >= data.total_pages}
                className="btn-ghost"
              >
                下一页
              </button>
            </nav>
          )}
        </div>
      </div>
    </div>
  );
}
