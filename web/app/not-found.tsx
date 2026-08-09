import Link from 'next/link';

export const metadata = { title: '页面不存在 · GitHub 精品项目严选' };

export default function NotFound() {
  return (
    <div className="card mx-auto flex max-w-md flex-col items-center gap-4 py-16 text-center">
      <span className="text-4xl">🔍</span>
      <h1 className="text-lg font-semibold text-white">404 · 页面不存在</h1>
      <p className="text-sm text-slate-400">
        这个项目可能已被移除，或链接已经失效。回到首页继续筛选真正能用的开源项目。
      </p>
      <div className="flex gap-3">
        <Link href="/" className="btn-primary">
          回首页
        </Link>
        <Link href="/explore" className="btn-ghost">
          去筛选浏览
        </Link>
      </div>
    </div>
  );
}
