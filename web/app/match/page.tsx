import { Suspense } from 'react';
import { MatchClient } from '@/components/MatchClient';

export const metadata = { title: 'AI 匹配结果 · GitHub 精品项目严选' };

export default function MatchPage() {
  return (
    <Suspense fallback={<div className="card text-center text-slate-500">加载中…</div>}>
      <MatchClient />
    </Suspense>
  );
}
