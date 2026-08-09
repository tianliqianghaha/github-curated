/** 路由级 loading.tsx 统一骨架：与 .card 同风格，避免每个页面复制一份。 */
export function PageLoading({ label = '加载中…' }: { label?: string }) {
  return (
    <div className="card flex min-h-[40vh] flex-col items-center justify-center gap-3 text-slate-500">
      <div className="h-8 w-8 animate-spin rounded-full border-2 border-ink-line border-t-accent" />
      <p className="text-sm">{label}</p>
    </div>
  );
}
