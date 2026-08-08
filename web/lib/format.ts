/**
 * 纯展示格式化工具。
 *
 * 必须放在没有 'use client' 的模块里：服务端组件如果从客户端组件文件里 import
 * 普通函数，Next.js 会把它替换成客户端引用代理，服务端调用时报
 * "(0 , l.an) is not a function"。
 */

export function formatCount(value: number): string {
  if (value >= 1000) return `${(value / 1000).toFixed(1).replace(/\.0$/, '')}k`;
  return String(value);
}

export function relativeTime(iso: string | null): string {
  if (!iso) return '未知';
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  if (days < 1) return '今天';
  if (days < 30) return `${days} 天前`;
  if (days < 365) return `${Math.floor(days / 30)} 个月前`;
  return `${Math.floor(days / 365)} 年前`;
}

export function projectHref(fullName: string): string {
  return `/project/${fullName}`;
}

export const SETUP_LABEL: Record<number, string> = {
  1: '极简', 2: '简单', 3: '中等', 4: '偏复杂', 5: '复杂',
};

export const OPS_LABEL: Record<number, string> = {
  1: '极低', 2: '低', 3: '中等', 4: '较高', 5: '高',
};

export const RISK_LABEL: Record<string, string> = {
  deprecated: '已废弃',
  stale: '半年无提交',
  'very-stale': '长期无提交',
  'star-decline': 'Star 下滑',
  'suspicious-surge': '增长异常',
  'no-release': '无正式版本',
  unresponsive: 'Issue 无回应',
};
