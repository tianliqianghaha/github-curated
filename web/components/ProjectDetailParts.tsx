/** 详情页的图表与交互（需求文档 9.6：雷达图 + 趋势图 + 找同类 + 问AI）。 */
'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import {
  CartesianGrid, Legend, Line, LineChart, PolarAngleAxis, PolarGrid,
  PolarRadiusAxis, Radar, RadarChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { api } from '@/lib/api';
import { useAppStore } from '@/lib/store';
import type { HistoryResponse, ProjectDetail, ScoreDetail } from '@/lib/types';

const PENALTY_LABEL: Record<string, string> = {
  inactive_180_365d: '180-365天无提交',
  inactive_365_730d: '365-730天无提交',
  inactive_over_730d: '超过730天无提交',
  deprecated: '标记废弃',
  star_decline_90d: '90天Star净减少',
  surge_low_contributors: '暴涨但维护者少',
  no_release_ever: '从未发布Release',
  issues_no_response_90d: '90天Issue无回复',
};

export function ScoreRadar({ repoId }: { repoId: number }) {
  const [score, setScore] = useState<ScoreDetail | null>(null);
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    api
      .get<ScoreDetail>(`/v1/projects/${repoId}/score`)
      .then(setScore)
      .catch(() => setMissing(true));
  }, [repoId]);

  if (missing) {
    return (
      <div className="card">
        <h2 className="mb-2 text-sm font-medium text-slate-300">评分</h2>
        <p className="text-sm text-slate-500">还没有评分明细，等下一次评估任务跑完就有了。</p>
      </div>
    );
  }
  if (!score) return <div className="card animate-pulse text-sm text-slate-600">加载评分…</div>;

  // 雷达图要的是归一化后的百分比，否则满分12的维度会被满分20的压扁
  const chartData = score.radar.map((item) => ({
    label: item.label,
    value: Math.round(item.ratio * 100),
    raw: `${item.score} / ${item.max}`,
  }));

  return (
    <div className="card">
      <div className="flex items-baseline justify-between">
        <h2 className="text-sm font-medium text-slate-300">评分 {score.final_score} / 100</h2>
        {score.pass_auto_channel && (
          <span className="chip-accent">✅ 自动通道入选（{score.auto_channel_type}）</span>
        )}
      </div>

      <div className="mt-3 h-64">
        <ResponsiveContainer width="100%" height="100%">
          <RadarChart data={chartData} outerRadius="72%">
            <PolarGrid stroke="#21262d" />
            <PolarAngleAxis dataKey="label" tick={{ fill: '#8b949e', fontSize: 11 }} />
            <PolarRadiusAxis domain={[0, 100]} tick={{ fill: '#484f58', fontSize: 9 }} />
            <Radar dataKey="value" stroke="#2f81f7" fill="#2f81f7" fillOpacity={0.35} />
            <Tooltip
              contentStyle={{ background: '#161b22', border: '1px solid #21262d', borderRadius: 8, fontSize: 12 }}
              formatter={(value: number, _name, payload) => [
                `${value}% (${(payload?.payload as { raw: string })?.raw})`, '得分',
              ]}
            />
          </RadarChart>
        </ResponsiveContainer>
      </div>

      <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 font-mono text-xs text-slate-500 sm:grid-cols-4">
        {score.radar.map((item) => (
          <div key={item.key} className="flex justify-between">
            <span>{item.label}</span>
            <span className="text-slate-400">{item.score}/{item.max}</span>
          </div>
        ))}
      </div>

      {Object.keys(score.penalty_detail).length > 0 && (
        <div className="mt-3 border-t border-ink-line pt-3">
          <p className="mb-1.5 text-xs text-slate-500">扣分明细（总计 {score.penalty_total}）</p>
          <ul className="space-y-1 font-mono text-xs text-red-400">
            {Object.entries(score.penalty_detail).map(([key, value]) => (
              <li key={key} className="flex justify-between">
                <span>{PENALTY_LABEL[key] ?? key}</span>
                <span>{value}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {score.penalty_exempted && score.exemption_reason && (
        <p className="mt-3 border-t border-ink-line pt-3 text-xs text-emerald-500">
          ✅ {score.exemption_reason}
        </p>
      )}

      <p className="mt-3 text-xs text-slate-600">
        {score.risk_flags.length > 0 ? `⚠️ 风险标记：${score.risk_flags.join('、')}` : '⚠️ 风险标记：无'}
        {score.eval_date && ` · 评估于 ${score.eval_date}`}
      </p>
    </div>
  );
}

export function GrowthChart({ repoId }: { repoId: number }) {
  const [history, setHistory] = useState<HistoryResponse | null>(null);

  useEffect(() => {
    api.get<HistoryResponse>(`/v1/projects/${repoId}/history?days=365`).then(setHistory).catch(() => setHistory(null));
  }, [repoId]);

  if (!history) return null;

  if (history.snapshots.length < 2) {
    return (
      <div className="card">
        <h2 className="mb-2 text-sm font-medium text-slate-300">增长趋势</h2>
        <p className="text-sm text-slate-500">
          历史快照还不够画趋势图。GitHub API 不提供历史 Star 数，需要系统每天自建快照，
          连续运行一段时间后这里才有曲线。
        </p>
      </div>
    );
  }

  return (
    <div className="card">
      <h2 className="mb-3 text-sm font-medium text-slate-300">增长趋势</h2>
      <div className="h-56">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={history.snapshots}>
            <CartesianGrid stroke="#21262d" strokeDasharray="3 3" />
            <XAxis dataKey="date" tick={{ fill: '#484f58', fontSize: 10 }} />
            <YAxis tick={{ fill: '#484f58', fontSize: 10 }} />
            <Tooltip contentStyle={{ background: '#161b22', border: '1px solid #21262d', borderRadius: 8, fontSize: 12 }} />
            <Legend wrapperStyle={{ fontSize: 11 }} />
            <Line type="monotone" dataKey="stars" name="Stars" stroke="#e3b341" dot={false} strokeWidth={2} />
            <Line type="monotone" dataKey="forks" name="Forks" stroke="#2f81f7" dot={false} strokeWidth={2} />
            <Line type="monotone" dataKey="commit_count_30d" name="30天提交" stroke="#3fb950" dot={false} strokeWidth={2} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

export function DetailActions({ project }: { project: ProjectDetail }) {
  const router = useRouter();
  const store = useAppStore();
  const [asking, setAsking] = useState(false);
  const [question, setQuestion] = useState('');
  const [answerOpen, setAnswerOpen] = useState(false);
  const inCompare = store.isInCompare(project.repo_id);

  /** 「找同类」：用该项目的能力标签预填筛选（9.10）*/
  const findSimilar = async () => {
    try {
      const response = await api.post<{ filters: Record<string, unknown> }>(
        '/v1/filters/from-intent',
        { repo_id: project.repo_id },
      );
      const search = new URLSearchParams();
      for (const [key, value] of Object.entries(response.filters)) {
        if (value) search.set(key, String(value));
      }
      router.push(`/explore?${search.toString()}`);
    } catch {
      router.push(`/explore?capability_tags=${encodeURIComponent(project.capability_tags[0] ?? '')}`);
    }
  };

  /** 「问AI」：带着该项目上下文发起匹配 */
  const askAi = () => {
    const text = question.trim() || `${project.full_name} 适合什么场景？有没有更合适的替代？`;
    setAsking(true);
    router.push(`/match?q=${encodeURIComponent(text)}`);
  };

  return (
    <div className="card">
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => {
            if (inCompare) store.removeFromCompare(project.repo_id);
            else store.addToCompare({ repo_id: project.repo_id, full_name: project.full_name });
          }}
          className={inCompare ? 'btn-primary' : 'btn-ghost'}
        >
          {inCompare ? '✓ 已加入对比' : '📋 加入对比'}
        </button>
        <button type="button" onClick={findSimilar} className="btn-ghost">🔍 找同类</button>
        <button type="button" onClick={() => setAnswerOpen(!answerOpen)} className="btn-ghost">
          💬 问 AI
        </button>
        <a href={project.url} target="_blank" rel="noreferrer" className="btn-ghost">GitHub ↗</a>
        {project.display.website_url && (
          <a href={project.display.website_url} target="_blank" rel="noreferrer" className="btn-ghost">🌐 官网</a>
        )}
        {project.display.doc_url && (
          <a href={project.display.doc_url} target="_blank" rel="noreferrer" className="btn-ghost">📖 文档</a>
        )}
      </div>

      {answerOpen && (
        <div className="mt-3 flex gap-2">
          <input
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={(event) => { if (event.key === 'Enter') askAi(); }}
            placeholder={`关于 ${project.full_name} 想问什么？例如"它适合小团队做知识库吗"`}
            className="input"
          />
          <button type="button" onClick={askAi} disabled={asking} className="btn-primary shrink-0">
            问
          </button>
        </div>
      )}
    </div>
  );
}

export function SimilarProjects({ repoId }: { repoId: number }) {
  const [projects, setProjects] = useState<{ repo_id: number; full_name: string; capability_summary: string | null }[]>([]);

  useEffect(() => {
    api
      .get<{ results: { repo_id: number; full_name: string; capability_summary: string | null }[] }>(
        `/v1/projects/${repoId}/similar?limit=6`,
      )
      .then((response) => setProjects(response.results))
      .catch(() => setProjects([]));
  }, [repoId]);

  if (projects.length === 0) return null;

  return (
    <div className="card">
      <h2 className="mb-3 text-sm font-medium text-slate-300">相似项目</h2>
      <ul className="space-y-2">
        {projects.map((project) => (
          <li key={project.repo_id}>
            <Link href={`/project/${project.full_name}`} className="font-mono text-sm text-slate-300 hover:text-accent">
              {project.full_name}
            </Link>
            {project.capability_summary && (
              <p className="line-clamp-1 text-xs text-slate-500">{project.capability_summary}</p>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ReadmePreview({ repoId }: { repoId: number }) {
  const [readme, setReadme] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open || readme !== null) return;
    api
      .get<{ readme: string }>(`/v1/projects/${repoId}/readme?max_chars=20000`)
      .then((response) => setReadme(response.readme))
      .catch(() => setReadme(''));
  }, [open, readme, repoId]);

  return (
    <div className="card">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        className="flex w-full items-center justify-between text-sm font-medium text-slate-300"
      >
        <span>README 预览</span>
        <span className="text-slate-600">{open ? '收起 ▲' : '展开 ▼'}</span>
      </button>
      {open && (
        <div className="mt-3 max-h-[32rem] overflow-y-auto rounded-lg bg-ink p-3">
          {readme === null ? (
            <p className="text-sm text-slate-600">加载中…</p>
          ) : readme ? (
            <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-slate-400">
              {readme}
            </pre>
          ) : (
            <p className="text-sm text-slate-600">没有抓到 README</p>
          )}
        </div>
      )}
    </div>
  );
}
