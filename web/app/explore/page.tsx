import { Suspense } from 'react';
import { ExploreClient } from '@/components/ExploreClient';

export const metadata = { title: '筛选浏览 · GitHub 精品项目严选' };

export default function ExplorePage() {
  return (
    <Suspense fallback={<div className="card text-center text-slate-500">加载筛选面板…</div>}>
      <ExploreClient />
    </Suspense>
  );
}
