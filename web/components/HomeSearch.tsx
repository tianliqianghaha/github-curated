/** 首页搜索框 + 场景卡片（需求文档 9.3）。 */
'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import type { Scenario } from '@/lib/types';

const PLACEHOLDER_EXAMPLES = [
  '我要给团队找一个 Go 写的 API 网关，要支持限流和认证，生产环境用',
  '给公司搭内部知识库，私有化部署，RAG，2个后端，Python 栈',
  '想学 Kubernetes，有什么好教程',
  '本地跑大模型，要简单，一个人用',
];

export function HomeSearch({ scenarios }: { scenarios: Scenario[] }) {
  const router = useRouter();
  const [query, setQuery] = useState('');
  const [example] = useState(
    () => PLACEHOLDER_EXAMPLES[Math.floor(Math.random() * PLACEHOLDER_EXAMPLES.length)],
  );

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = query.trim();
    if (!trimmed) return;
    router.push(`/match?q=${encodeURIComponent(trimmed)}`);
  };

  return (
    <>
      <form onSubmit={submit} className="card border-accent/30">
        <label htmlFor="home-query" className="mb-2 block text-sm text-slate-300">
          💬 描述你的需求，我帮你找最合适的项目
        </label>
        <textarea
          id="home-query"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            // 回车提交，Shift+回车换行 —— 这是对话框的通用预期
            if (event.key === 'Enter' && !event.shiftKey) submit(event);
          }}
          rows={3}
          placeholder={`例如：${example}`}
          className="input resize-none font-normal"
        />
        <div className="mt-3 flex items-center justify-between gap-3">
          <button
            type="button"
            onClick={() => setQuery(example)}
            className="text-xs text-slate-500 hover:text-accent"
          >
            试试这个例子
          </button>
          <button type="submit" disabled={!query.trim()} className="btn-primary">
            匹配 →
          </button>
        </div>
      </form>

      <section className="mt-8">
        <h2 className="mb-3 text-sm text-slate-400">或者选一个场景：</h2>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {scenarios.map((scenario) => (
            <Link
              key={scenario.slug}
              href={`/match?scenario=${scenario.slug}`}
              className="card card-hover flex flex-col items-center gap-1.5 py-4 text-center"
            >
              <span className="text-2xl">{scenario.icon}</span>
              <span className="text-sm font-medium text-white">{scenario.name}</span>
              <span className="text-[11px] leading-tight text-slate-500">{scenario.description}</span>
            </Link>
          ))}
        </div>
      </section>
    </>
  );
}
