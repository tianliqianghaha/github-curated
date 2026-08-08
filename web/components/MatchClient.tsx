/** AI 匹配结果页（需求文档 9.4）：解析展示 + Top N 卡片 + 追问细化 + 双向联动。 */
'use client';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';
import { formatCount, projectHref, relativeTime } from '@/lib/format';
import { api } from '@/lib/api';
import { useAppStore, MAX_COMPARE } from '@/lib/store';
import type { Intent, MatchResponse, MatchResult } from '@/lib/types';

const MEDALS = ['🥇', '🥈', '🥉'];
const SETUP_LABEL: Record<number, string> = { 1: '极简', 2: '简单', 3: '中等', 4: '偏复杂', 5: '复杂' };
const OPS_LABEL: Record<number, string> = { 1: '极低', 2: '低', 3: '中等', 4: '较高', 5: '高' };
const TEAM_LABEL: Record<string, string> = {
  solo: '个人', small: '小团队', medium: '中型团队', large: '大团队', any: '不限',
};
const DEPLOY_LABEL: Record<string, string> = {
  'self-hosted': '私有化部署', cloud: '云服务', any: '不限',
};
const MATURITY_LABEL: Record<string, string> = {
  experimental: '尝鲜/实验', production: '生产环境', enterprise: '企业级',
};

function IntentSummary({ intent }: { intent: Intent }) {
  const c = intent.constraints;
  const parts = [
    intent.domain && `场景=${intent.domain}`,
    c.language.length > 0 && `语言=${c.language.join('/')}`,
    c.deployment !== 'any' && DEPLOY_LABEL[c.deployment],
    c.team_size !== 'any' && TEAM_LABEL[c.team_size],
    MATURITY_LABEL[c.maturity],
    c.license_preference === 'permissive' && '偏好宽松 License',
  ].filter(Boolean);

  return (
    <div className="card bg-ink/60 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-slate-500">解析：</span>
        {intent.capabilities_needed.length > 0 ? (
          intent.capabilities_needed.map((tag) => (
            <span key={tag} className="chip-accent">{tag}</span>
          ))
        ) : (
          <span className="text-slate-500">未识别到具体能力需求</span>
        )}
      </div>
      {parts.length > 0 && (
        <p className="mt-2 text-slate-400">
          <span className="text-slate-500">约束：</span> {parts.join(' · ')}
        </p>
      )}
      {intent.soft_preferences.length > 0 && (
        <p className="mt-1 text-slate-400">
          <span className="text-slate-500">偏好：</span> {intent.soft_preferences.join(' · ')}
        </p>
      )}
      {intent.exclude.length > 0 && (
        <p className="mt-1 text-slate-400">
          <span className="text-slate-500">排除：</span> {intent.exclude.join(' · ')}
        </p>
      )}
      <p className="mt-2 font-mono text-xs text-slate-600">
        置信度 {(intent.confidence * 100).toFixed(0)}%
        {intent.degraded && ' · 关键词解析（未启用 LLM）'}
      </p>
    </div>
  );
}

function ResultCard({ result, onCompareToggle, inCompare }: {
  result: MatchResult;
  onCompareToggle: () => void;
  inCompare: boolean;
}) {
  const medal = result.rank <= 3 ? MEDALS[result.rank - 1] : `#${result.rank}`;

  return (
    <article className="card card-hover">
      <div className="flex items-start justify-between gap-3">
        <h3 className="flex min-w-0 items-center gap-2">
          <span className="text-lg">{medal}</span>
          <Link href={projectHref(result.full_name)} className="truncate font-mono text-base font-medium text-white hover:text-accent">
            {result.full_name}
          </Link>
        </h3>
        <div className="shrink-0 text-right">
          <div className="font-mono text-sm text-accent">匹配度 {result.match_score}%</div>
          <div className="font-mono text-xs text-slate-600">综合 {result.total_score} 分</div>
        </div>
      </div>

      {result.match_reason && (
        <div className="mt-3 rounded-lg bg-accent-soft p-3 text-sm leading-relaxed text-slate-200">
          <span className="mr-1">💡</span>
          <span className="text-slate-400">为什么推荐给你：</span>
          <p className="mt-1">{result.match_reason}</p>
        </div>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 font-mono text-xs text-slate-500">
        <span className="text-amber-400">⭐{formatCount(result.stars)}</span>
        {result.language && <span className="text-slate-400">{result.language}</span>}
        {result.license && <span>{result.license}</span>}
        <span>👥{formatCount(result.contributors_count)}</span>
        {result.depended_on_by_count > 0 && <span>🔗被{formatCount(result.depended_on_by_count)}仓库依赖</span>}
        <span>⚙️上手:{SETUP_LABEL[result.setup_complexity] ?? '中'}</span>
        <span>🏢运维:{OPS_LABEL[result.ops_burden] ?? '中'}</span>
        {result.latest_release_at && <span>📦Release:{relativeTime(result.latest_release_at)}</span>}
      </div>

      {result.capability_tags.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {result.capability_tags.slice(0, 6).map((tag) => (
            <span key={tag} className="chip">{tag}</span>
          ))}
        </div>
      )}

      {result.risk_flags.length > 0 && (
        <p className="mt-2.5 font-mono text-xs text-amber-400">⚠️ {result.risk_flags.join(' · ')}</p>
      )}

      {/* 匹配分明细：让排序可解释，而不是一个黑箱数字 */}
      <details className="mt-3">
        <summary className="cursor-pointer font-mono text-xs text-slate-600 hover:text-slate-400">
          匹配分构成
        </summary>
        <div className="mt-2 space-y-1 font-mono text-xs text-slate-500">
          {Object.entries(result.match_detail).map(([key, value]) => (
            <div key={key} className="flex justify-between gap-4">
              <span>{key}</span>
              <span className={value < 0 ? 'text-red-400' : 'text-slate-400'}>{value}</span>
            </div>
          ))}
        </div>
      </details>

      <div className="mt-4 flex flex-wrap gap-2">
        <Link href={projectHref(result.full_name)} className="btn-ghost">查看详情</Link>
        <button type="button" onClick={onCompareToggle} className={inCompare ? 'btn-primary' : 'btn-ghost'}>
          {inCompare ? '✓ 已加入对比' : '加入对比'}
        </button>
        <a href={result.url} target="_blank" rel="noreferrer" className="btn-ghost">GitHub ↗</a>
      </div>
    </article>
  );
}

export function MatchClient() {
  const params = useSearchParams();
  const router = useRouter();
  const store = useAppStore();

  const [data, setData] = useState<MatchResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refineText, setRefineText] = useState('');
  const [refining, setRefining] = useState(false);
  const requestedRef = useRef<string>('');

  const query = params.get('q') ?? '';
  const scenario = params.get('scenario') ?? '';

  const runMatch = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const body: Record<string, unknown> = {};
      if (scenario) body.scenario_slug = scenario;
      if (query) body.query = query;
      if (store.myStack) body.saved_stack = store.myStack;

      const response = await api.post<MatchResponse>('/v1/match', body);
      setData(response);
      store.setSessionId(response.session_id);
      store.setLastIntent(response.intent as unknown as Record<string, unknown>);
    } catch (err) {
      setError(err instanceof Error ? err.message : '匹配失败');
    } finally {
      setLoading(false);
    }
    // store 每次渲染都是新对象引用，放进依赖会导致无限请求
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, scenario]);

  useEffect(() => {
    const key = `${scenario}|${query}`;
    if (!query && !scenario) {
      setLoading(false);
      return;
    }
    // 严格模式下 effect 会跑两次，去重避免重复请求
    if (requestedRef.current === key) return;
    requestedRef.current = key;
    void runMatch();
  }, [query, scenario, runMatch]);

  const refine = async (message: string) => {
    if (!data?.session_id || !message.trim()) return;
    setRefining(true);
    setError(null);
    try {
      const response = await api.post<MatchResponse>('/v1/match/refine', {
        session_id: data.session_id,
        message: message.trim(),
      });
      setData(response);
      store.setLastIntent(response.intent as unknown as Record<string, unknown>);
      setRefineText('');
    } catch (err) {
      setError(err instanceof Error ? err.message : '追问失败');
    } finally {
      setRefining(false);
    }
  };

  /** 「📊 切换列表视图」：intent → 筛选条件 → 跳 /explore（9.10）*/
  const switchToExplore = async () => {
    if (!data) return;
    try {
      const response = await api.post<{ filters: Record<string, unknown> }>(
        '/v1/filters/from-intent',
        { intent: data.intent },
      );
      const search = new URLSearchParams();
      for (const [key, value] of Object.entries(response.filters)) {
        if (value !== null && value !== undefined && value !== '') search.set(key, String(value));
      }
      router.push(`/explore?${search.toString()}`);
    } catch {
      router.push('/explore');
    }
  };

  const compareTop = () => {
    if (!data) return;
    store.clearCompare();
    for (const result of data.results.slice(0, MAX_COMPARE)) {
      store.addToCompare({ repo_id: result.repo_id, full_name: result.full_name });
    }
    router.push('/match/compare');
  };

  const handleSuggestion = (suggestion: string) => {
    if (suggestion.includes('对比')) return compareTop();
    if (suggestion.includes('更多同类')) return switchToExplore();
    if (suggestion.includes('轻量')) return refine('要更轻量的');
    if (suggestion.includes('团队规模')) return setRefineText('我们团队有 ');
    if (suggestion.includes('编程语言')) return setRefineText('限定语言：');
    return refine(suggestion);
  };

  if (!query && !scenario) {
    return (
      <div className="card text-center">
        <p className="text-slate-400">还没有输入需求</p>
        <Link href="/" className="btn-primary mt-4">回首页描述需求</Link>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-3xl space-y-5 pb-24">
      <div>
        <p className="text-sm text-slate-500">你的需求：</p>
        <p className="mt-1 text-lg text-white">
          {query ? `「${query}」` : `场景：${scenario}`}
        </p>
      </div>

      {loading && (
        <div className="card animate-pulse text-center text-slate-500">
          正在理解你的需求并匹配项目…
        </div>
      )}

      {error && (
        <div className="card border-red-900/50 bg-red-950/20 text-sm text-red-300">
          <p>匹配出错：{error}</p>
          <button type="button" onClick={() => void runMatch()} className="btn-ghost mt-3">重试</button>
        </div>
      )}

      {data && (
        <>
          <IntentSummary intent={data.intent} />

          {data.need_clarification && data.need_clarification.length > 0 && (
            <div className="card border-amber-900/40 bg-amber-950/20 text-sm text-amber-200/90">
              为了推荐更准，还想知道：{data.need_clarification.join('、')}。可以在下面补充。
            </div>
          )}

          {data.results.length === 0 ? (
            <div className="card text-center">
              <p className="text-slate-400">没有匹配到项目</p>
              <p className="mt-2 text-sm text-slate-500">
                可能是约束太严，或项目池里还没有这类项目。试试放宽语言/成熟度条件。
              </p>
              <div className="mt-4 flex justify-center gap-2">
                <button type="button" onClick={() => void refine('放宽条件，不限语言')} className="btn-ghost">
                  放宽条件
                </button>
                <Link href="/explore" className="btn-ghost">手动浏览全部</Link>
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              {data.results.map((result) => (
                <ResultCard
                  key={result.repo_id}
                  result={result}
                  inCompare={store.isInCompare(result.repo_id)}
                  onCompareToggle={() => {
                    if (store.isInCompare(result.repo_id)) store.removeFromCompare(result.repo_id);
                    else store.addToCompare({ repo_id: result.repo_id, full_name: result.full_name });
                  }}
                />
              ))}
            </div>
          )}

          {/* 追问细化（6.5）*/}
          <div className="card">
            <label htmlFor="refine" className="mb-2 block text-sm text-slate-300">
              💬 继续描述，我重新匹配
            </label>
            <div className="flex gap-2">
              <input
                id="refine"
                value={refineText}
                onChange={(event) => setRefineText(event.target.value)}
                onKeyDown={(event) => { if (event.key === 'Enter') void refine(refineText); }}
                placeholder="例如：太复杂了，要更轻量的 / 排除某个项目 / 团队只有 2 人"
                className="input"
              />
              <button
                type="button"
                onClick={() => void refine(refineText)}
                disabled={refining || !refineText.trim()}
                className="btn-primary shrink-0"
              >
                {refining ? '匹配中…' : '发送'}
              </button>
            </div>

            {data.follow_up_suggestions.length > 0 && (
              <div className="mt-3 flex flex-wrap gap-2">
                {data.follow_up_suggestions.map((suggestion) => (
                  <button
                    key={suggestion}
                    type="button"
                    onClick={() => handleSuggestion(suggestion)}
                    disabled={refining}
                    className="btn-ghost text-xs"
                  >
                    {suggestion}
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* 双向联动（9.10）*/}
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={switchToExplore} className="btn-ghost">📊 切换列表视图</button>
            {data.results.length >= 2 && (
              <button type="button" onClick={compareTop} className="btn-ghost">
                📋 对比前 {Math.min(data.results.length, MAX_COMPARE)} 个
              </button>
            )}
            <Link href="/" className="btn-ghost">🔄 换个需求</Link>
          </div>

          <details className="text-xs text-slate-600">
            <summary className="cursor-pointer hover:text-slate-400">匹配诊断</summary>
            <div className="mt-2 space-y-0.5 font-mono">
              <p>候选集 {data.diagnostics.candidates} · 向量召回 {data.diagnostics.recall_vector} · 标签召回 {data.diagnostics.recall_tag}</p>
              <p>耗时 {data.diagnostics.latency_ms}ms · 向量模式 {data.diagnostics.embedding_mode} · {data.cached ? '命中缓存' : '实时计算'}</p>
              <p>理由来源：LLM {data.diagnostics.reasons_by_llm} / 模板 {data.diagnostics.reasons_by_template}</p>
              {data.diagnostics.degraded && <p className="text-amber-500">运行在降级模式，精度低于完整模式</p>}
            </div>
          </details>
        </>
      )}
    </div>
  );
}
