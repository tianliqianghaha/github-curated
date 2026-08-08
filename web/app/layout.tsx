import type { Metadata } from 'next';
import Link from 'next/link';
import './globals.css';
import { CompareBar } from '@/components/CompareBar';
import { safeGet } from '@/lib/api';
import type { MetaResponse } from '@/lib/types';

export const metadata: Metadata = {
  title: 'GitHub 精品项目严选 · 找到真正能用的项目',
  description:
    '从 GitHub 严选生产可用项目，用 AI 理解每个项目能解决什么问题。带着需求来，带着答案走。',
};

const NAV = [
  { href: '/explore', label: '筛选浏览' },
  { href: '/ai', label: 'AI 专区' },
  { href: '/lists', label: '清单教程' },
  { href: '/leaderboard', label: '排行榜' },
  { href: '/about', label: '方法论' },
  { href: '/api-docs', label: 'API' },
];

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const meta = await safeGet<MetaResponse>('/v1/meta', 300);
  const degraded = meta?.ai_layer && !meta.ai_layer.llm_enabled;

  return (
    <html lang="zh-CN">
      <body>
        <header className="sticky top-0 z-40 border-b border-ink-line bg-ink/90 backdrop-blur">
          <div className="mx-auto flex h-14 max-w-7xl items-center gap-6 px-4">
            <Link href="/" className="flex items-center gap-2 font-semibold text-white">
              <span className="text-lg">🔍</span>
              <span className="hidden sm:inline">GitHub 精品项目严选</span>
              <span className="sm:hidden">严选</span>
            </Link>
            <nav className="flex flex-1 items-center gap-1 overflow-x-auto text-sm">
              {NAV.map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  className="whitespace-nowrap rounded-md px-2.5 py-1.5 text-slate-400 transition-colors hover:bg-ink-soft hover:text-white"
                >
                  {item.label}
                </Link>
              ))}
            </nav>
            {meta?.pool && (
              <span className="hidden shrink-0 font-mono text-xs text-slate-500 lg:inline">
                {meta.pool.active.toLocaleString()} 个在库
              </span>
            )}
          </div>
        </header>

        {/* 降级模式必须让用户看见：否则会以为匹配质量本来就这样 */}
        {degraded && (
          <div className="border-b border-amber-900/40 bg-amber-950/30 px-4 py-2 text-center text-xs text-amber-300/90">
            ⚠️ 当前未配置 LLM API Key，运行在降级模式：能力标注仅用规则层、语义向量为本地实现，
            匹配精度低于完整模式。
          </div>
        )}

        <main className="mx-auto min-h-[calc(100vh-14rem)] max-w-7xl px-4 py-8">{children}</main>

        <footer className="mt-16 border-t border-ink-line px-4 py-8">
          <div className="mx-auto max-w-7xl space-y-3 text-xs text-slate-500">
            <div className="flex flex-wrap gap-x-5 gap-y-2">
              <Link href="/about" className="hover:text-slate-300">筛选方法论</Link>
              <Link href="/api-docs" className="hover:text-slate-300">API 文档</Link>
              <a href="/api/v1/export?format=json&scope=all" className="hover:text-slate-300">JSON 导出</a>
              <a href="/api/v1/export?format=csv&scope=all" className="hover:text-slate-300">CSV 导出</a>
              <a href="/api/v1/rss?type=new" className="hover:text-slate-300">RSS 订阅</a>
              <a href="/api/v1/mcp/tools" className="hover:text-slate-300">MCP Server</a>
            </div>
            <p>
              License 信息来自 GitHub API，不构成法律建议。AI 能力标注与推荐理由由模型生成，仅供选型参考。
              评分反映可维护性与生产可用性信号，不代表项目质量的绝对排序。
            </p>
          </div>
        </footer>

        <CompareBar />
      </body>
    </html>
  );
}
