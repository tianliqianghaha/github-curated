import Link from 'next/link';
import { safeGet } from '@/lib/api';
import type { MetaResponse, StatsResponse } from '@/lib/types';

export const metadata = { title: '筛选方法论 · GitHub 精品项目严选' };
export const revalidate = 600;

const WEIGHT_LABELS: Record<string, string> = {
  stars_total: 'Stars 总量',
  recency: '近期活跃度',
  growth_30d: '增长势能（30天）',
  documentation: '文档质量',
  collaboration: '协作规模',
  versioning: '版本管理',
  community: '社区互动',
  depended_on: '被依赖数',
};
const WEIGHT_REASONS: Record<string, string> = {
  stars_total: '地板已保证 ≥1000 星，不需重奖',
  recency: '核心指标',
  growth_30d: '重要但非全部',
  documentation: '"有用" = 能看懂能用',
  collaboration: '多人维护 = 可持续',
  versioning: '有版本 = 成熟',
  community: '有人回应 = 活的',
  depended_on: '被依赖 = 真实生产有用',
};
const PENALTY_LABELS: Record<string, string> = {
  inactive_180_365d: '最后 Commit 在 180~365 天前',
  inactive_365_730d: '最后 Commit 在 365~730 天前',
  deprecated: '标记 deprecated',
  star_decline_90d: '近 90 天 Star 净减少',
  surge_low_contributors: '7 天暴涨但 Contributors ≤4',
  no_release_ever: '从未有 Release 且无 Tag',
  issues_no_response_90d: '90 天有 Issue 但零回复',
};

export default async function AboutPage() {
  const [meta, stats] = await Promise.all([
    safeGet<MetaResponse>('/v1/meta', 600),
    safeGet<StatsResponse>('/v1/stats', 600),
  ]);

  if (!meta) {
    return <div className="card text-center text-slate-500">方法论数据加载失败，稍后再试。</div>;
  }

  const m = meta.methodology;
  const weights = (m.scoring?.weights ?? {}) as Record<string, number>;
  const funnel = stats?.funnel;

  return (
    <div className="mx-auto max-w-3xl space-y-6 pb-24">
      <header>
        <h1 className="text-2xl font-bold text-white">我们是怎么筛的</h1>
        <p className="mt-2 text-sm text-slate-400">
          筛选规则全部公开、可审计。规则文件在 Git 仓库里版本化管理，每次调整都有记录。
          你可以据此判断这个池子值不值得信。
        </p>
      </header>

      {/* 漏斗可视化（9.9）*/}
      <section className="card">
        <h2 className="mb-3 text-sm font-medium text-slate-300">五层筛选漏斗</h2>
        <div className="space-y-2 text-sm">
          {[
            { label: 'GitHub 全量仓库（估算）', value: funnel?.github_total_estimate, note: '起点' },
            { label: '已扫描入库', value: funnel?.scanned, note: '进入评估流程' },
            { label: '第一/二层淘汰', value: funnel?.rejected_floor_or_gate, note: '未过地板或有用性硬门槛' },
            { label: '第三层自动通道保送', value: funnel?.auto_qualified, note: '行业标杆 + 合规校验通过' },
            { label: '观察池', value: funnel?.watch_pool, note: `${m.scoring?.threshold_watch}-${m.scoring?.threshold_active} 分，30天后重评` },
            { label: '最终精品池', value: funnel?.active_pool, note: '对外可见', highlight: true },
          ].map((row) => (
            <div key={row.label} className={`flex items-baseline justify-between gap-3 rounded-md px-2.5 py-2 ${row.highlight ? 'bg-accent-soft' : 'bg-ink'}`}>
              <span className={row.highlight ? 'text-accent' : 'text-slate-400'}>{row.label}</span>
              <span className="flex items-baseline gap-2">
                <span className={`font-mono ${row.highlight ? 'text-accent' : 'text-slate-300'}`}>
                  {row.value !== undefined ? row.value.toLocaleString() : '—'}
                </span>
                <span className="text-xs text-slate-600">{row.note}</span>
              </span>
            </div>
          ))}
        </div>
      </section>

      <section className="card">
        <h2 className="mb-2 text-sm font-medium text-slate-300">第一层：绝对地板</h2>
        <ul className="space-y-1 font-mono text-xs text-slate-400">
          <li>Stars ≥ {String(m.floor?.min_stars)}</li>
          <li>{String(m.floor?.max_inactive_days)} 天内有 Commit</li>
          <li>非 Fork、非归档、非空仓库</li>
        </ul>
      </section>

      <section className="card">
        <h2 className="mb-2 text-sm font-medium text-slate-300">第二层：有用性硬门槛（四条 AND，不满足直接淘汰）</h2>
        <ul className="space-y-1 font-mono text-xs text-slate-400">
          <li>必须有 OSI 认证的开源 License</li>
          <li>README ≥ {String(m.utility_gate?.readme_min_length)} 字且包含使用说明</li>
          <li>Contributors ≥ {String(m.utility_gate?.min_contributors)}</li>
          <li>{String(m.utility_gate?.require_commit_within_days)} 天内有 Commit</li>
        </ul>
        <p className="mt-2 text-xs text-slate-600">
          白名单仅可豁免：{((m.utility_gate?.whitelist_exempt ?? []) as string[]).join('、') || '无'}
          —— License 和文档是"有用性"的底线，不给豁免。
        </p>
      </section>

      <section className="card">
        <h2 className="mb-2 text-sm font-medium text-slate-300">第三层：自动通道（行业标杆保送）</h2>
        <p className="mb-2 text-xs text-slate-500">命中任一条件即可保送，但必须先通过合规校验；不通过则回退到积分制。</p>
        <ul className="space-y-1 font-mono text-xs text-slate-400">
          {Object.entries((m.auto_qualify?.channels ?? {}) as Record<string, number>).map(([key, value]) => (
            <li key={key}>{key} ≥ {value.toLocaleString()}</li>
          ))}
        </ul>
        <p className="mt-2 text-xs text-slate-600">
          暴涨通道额外要求：Contributors ≥ {String((m.auto_qualify?.surge_extra_requirement as Record<string, unknown>)?.min_contributors)}
          {' 且 30天提交 ≥ '}{String((m.auto_qualify?.surge_extra_requirement as Record<string, unknown>)?.min_commits_30d)}
          {' '}（防刷星）
        </p>
      </section>

      <section className="card">
        <h2 className="mb-3 text-sm font-medium text-slate-300">第四层：8 维 100 分制</h2>
        <table className="w-full text-left text-xs">
          <thead className="text-slate-500">
            <tr>
              <th className="pb-2">维度</th>
              <th className="pb-2 text-right">满分</th>
              <th className="pb-2 pl-4">设计理由</th>
            </tr>
          </thead>
          <tbody className="font-mono text-slate-400">
            {Object.entries(weights).map(([key, value]) => (
              <tr key={key} className="border-t border-ink-line/60">
                <td className="py-1.5">{WEIGHT_LABELS[key] ?? key}</td>
                <td className="py-1.5 text-right text-slate-300">{value}</td>
                <td className="py-1.5 pl-4 font-sans text-slate-500">{WEIGHT_REASONS[key] ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-3 text-xs text-slate-500">
          ≥ <span className="font-mono text-slate-300">{String(m.scoring?.threshold_active)}</span> 分入选精品池，
          <span className="font-mono text-slate-300">{String(m.scoring?.threshold_watch)}</span>–
          <span className="font-mono text-slate-300">{String(m.scoring?.threshold_active)}</span> 分进观察池。
        </p>
      </section>

      <section className="card">
        <h2 className="mb-2 text-sm font-medium text-slate-300">衰减惩罚</h2>
        <table className="w-full text-left text-xs">
          <tbody className="font-mono text-slate-400">
            {Object.entries((m.penalties ?? {}) as Record<string, number>)
              .filter(([key]) => key in PENALTY_LABELS)
              .map(([key, value]) => (
                <tr key={key} className="border-t border-ink-line/60">
                  <td className="py-1.5 font-sans text-slate-400">{PENALTY_LABELS[key]}</td>
                  <td className="py-1.5 text-right text-red-400">{value}</td>
                </tr>
              ))}
          </tbody>
        </table>
        <p className="mt-2 text-xs text-slate-600">
          不活跃惩罚在被依赖数 ≥ {String(m.penalties?.inactive_penalty_exempt_depended_on)} 时豁免
          —— 一个被几百个项目依赖的稳定库，半年不提交不代表它没用了。
          标记 deprecated 无豁免。
        </p>
      </section>

      <section className="card">
        <h2 className="mb-2 text-sm font-medium text-slate-300">AI 能力标注方法</h2>
        <p className="text-sm text-slate-400">三层叠加，逐层增强：</p>
        <ol className="mt-2 space-y-1.5 text-xs text-slate-400">
          <li><span className="text-slate-300">① 规则提取</span>：topics / README 关键词 / 依赖列表 / 仓库类型 / 语言 → 能力标签。零成本、即时可用。</li>
          <li><span className="text-slate-300">② LLM 标注</span>：把 README 前 {String(m.ai_detection ? 3000 : 3000)} 字 + 描述 + 依赖交给模型，生成"它能帮你做什么"的摘要和场景标签。</li>
          <li><span className="text-slate-300">③ 人工校准</span>：Top 200 精选项目由编辑逐个审核，审核过的记录不再被自动流程覆盖。</li>
        </ol>
        <div className="mt-3 rounded-md bg-ink p-2.5 font-mono text-xs text-slate-500">
          <p>能力标注模型：{meta.ai_layer.capability_model}</p>
          <p>向量模型：{meta.ai_layer.embedding_model}（{meta.ai_layer.embedding_dims} 维）</p>
          <p className={meta.ai_layer.llm_enabled ? 'text-emerald-500' : 'text-amber-500'}>
            {meta.ai_layer.note}
          </p>
        </div>
        <p className="mt-2 text-xs text-slate-500">
          AI 相关识别用五路信号投票（topic / 仓库名 / 依赖 / 描述 / 所属组织），
          置信度 ≥ {String(m.ai_detection?.confidence_threshold)} 才判定为 AI 项目，
          子分类取最强匹配的一个：{(m.ai_categories ?? []).join(' / ')}
        </p>
      </section>

      <section className="card">
        <h2 className="mb-2 text-sm font-medium text-slate-300">更新频率与状态流转</h2>
        <ul className="space-y-1 font-mono text-xs text-slate-400">
          <li>每日 {String(m.schedule?.daily_sync)} UTC —— 增量拉取、重评分、状态流转、同步索引</li>
          <li>每周 {String(m.schedule?.weekly_full)} UTC —— 发现新候选、依赖数更新、LLM 批量标注、全量重建索引、静态导出</li>
          <li>每月 {String(m.schedule?.monthly_reeval)} UTC —— 全量重评、AI 标记重扫描、能力标签重标注</li>
          <li>每小时 —— 实时风险扫描（归档 / 废弃 / Star 暴跌立即重评）</li>
        </ul>
        <p className="mt-2 text-xs text-slate-500">
          状态流转：<span className="font-mono">active</span>（在库可见）→
          <span className="font-mono"> watch</span>（观察池，不对外可见，{String(m.watch_pool?.re_eval_days)} 天后重评）→
          <span className="font-mono"> removed</span>（连续 {String(m.watch_pool?.max_consecutive_failures)} 次未达标才移除，
          避免单次数据抖动就把项目踢掉）。
          {meta.pool.last_evaluated && ` 最近一次评估：${meta.pool.last_evaluated.slice(0, 16).replace('T', ' ')}`}
        </p>
      </section>

      <section className="card border-amber-900/40 bg-amber-950/10">
        <h2 className="mb-2 text-sm font-medium text-amber-200">免责声明</h2>
        <ul className="space-y-1.5 text-xs text-amber-200/70">
          {meta.disclaimer.map((line) => <li key={line}>· {line}</li>)}
        </ul>
      </section>

      <section className="card">
        <h2 className="mb-2 text-sm font-medium text-slate-300">发现问题？</h2>
        <p className="text-sm text-slate-400">
          规则是死的，误判难免。如果你发现某个好项目被误杀、或某个项目的能力标注不准，
          可以通过管理接口提交白名单申请或报告误判：
        </p>
        <pre className="mt-2 overflow-x-auto rounded-md bg-ink p-2.5 font-mono text-xs text-slate-500">
{`# 建议收录新项目
POST /v1/admin/collect  {"full_names": ["owner/repo"]}

# 申请白名单豁免
POST /v1/admin/whitelist  {"repo_id": 123, "reason": "...", "exempt_rules": ["min_contributors"]}`}
        </pre>
        <Link href="/api-docs" className="link mt-3 inline-block text-sm">查看完整 API 文档 →</Link>
      </section>
    </div>
  );
}
