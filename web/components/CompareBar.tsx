/** 底部对比浮条：跨页面保持选中的项目（需求文档 9.7 最多4个）。 */
'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { useAppStore, MAX_COMPARE } from '@/lib/store';

export function CompareBar() {
  const { compareList, removeFromCompare, clearCompare } = useAppStore();
  const [mounted, setMounted] = useState(false);

  // localStorage 持久化的状态在服务端渲染时不存在，直接渲染会 hydration 不一致
  useEffect(() => setMounted(true), []);

  if (!mounted || compareList.length === 0) return null;

  return (
    <div className="fixed inset-x-0 bottom-0 z-50 border-t border-ink-line bg-ink-soft/95 backdrop-blur">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-3 px-4 py-3">
        <span className="shrink-0 text-sm text-slate-400">
          📋 对比清单 <span className="font-mono">{compareList.length}/{MAX_COMPARE}</span>
        </span>
        <div className="flex min-w-0 flex-1 flex-wrap gap-2">
          {compareList.map((item) => (
            <span key={item.repo_id} className="flex items-center gap-1.5 rounded-md border border-ink-line bg-ink px-2 py-1 font-mono text-xs">
              {item.full_name}
              <button
                type="button"
                onClick={() => removeFromCompare(item.repo_id)}
                className="text-slate-500 hover:text-red-400"
                aria-label={`移除 ${item.full_name}`}
              >
                ×
              </button>
            </span>
          ))}
        </div>
        <button type="button" onClick={clearCompare} className="btn-ghost shrink-0">清空</button>
        <Link
          href="/match/compare"
          className={compareList.length >= 2 ? 'btn-primary shrink-0' : 'btn-ghost shrink-0 pointer-events-none opacity-50'}
        >
          开始对比 →
        </Link>
      </div>
    </div>
  );
}
