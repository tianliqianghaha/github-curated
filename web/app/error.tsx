'use client';

/** 根 Error Boundary：任意页面/组件抛错时兜底，避免整站白屏（Next.js 内置约定）。 */
import { useEffect } from 'react';

export default function ErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error('[app] unhandled render error:', error);
  }, [error]);

  return (
    <div className="card mx-auto flex max-w-md flex-col items-center gap-4 py-16 text-center">
      <span className="text-4xl">⚠️</span>
      <h1 className="text-lg font-semibold text-white">页面出错了</h1>
      <p className="text-sm text-slate-400">
        渲染时发生了未预期的错误{error.digest ? `（错误码 ${error.digest}）` : ''}，请重试。
      </p>
      <div className="flex gap-3">
        <button type="button" className="btn-primary" onClick={reset}>
          重试
        </button>
        <a href="/" className="btn-ghost">
          回首页
        </a>
      </div>
    </div>
  );
}
