/**
 * API 客户端。
 *
 * 服务端渲染时直连 api 容器（API_INTERNAL_BASE），浏览器侧走 /api 反代 ——
 * 这样后端端口不用对外暴露，也没有跨域问题。
 */

const SERVER_BASE = process.env.API_INTERNAL_BASE || 'http://localhost:8000';
const CLIENT_BASE = process.env.NEXT_PUBLIC_API_BASE || '/api';

export function apiBase(): string {
  return typeof window === 'undefined' ? SERVER_BASE : CLIENT_BASE;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

type FetchOptions = RequestInit & { revalidate?: number };

async function request<T>(path: string, options: FetchOptions = {}): Promise<T> {
  const { revalidate, ...init } = options;
  const url = `${apiBase()}${path}`;

  // Next.js 已经扩展了 RequestInit，带 next.revalidate 字段，不用自己再声明
  const config: RequestInit = {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init.headers || {}) },
  };
  // 服务端渲染时用 ISR 缓存；客户端交互一律实时
  if (typeof window === 'undefined') {
    if (revalidate === undefined) config.cache = 'no-store';
    else config.next = { revalidate };
  }

  const response = await fetch(url, config);
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (body?.detail) detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* 响应体不是 JSON，用状态码兜底 */
    }
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}

export const api = {
  get: <T>(path: string, options?: FetchOptions) => request<T>(path, { ...options, method: 'GET' }),
  post: <T>(path: string, body?: unknown, options?: FetchOptions) =>
    request<T>(path, { ...options, method: 'POST', body: body ? JSON.stringify(body) : undefined }),
  put: <T>(path: string, body?: unknown, options?: FetchOptions) =>
    request<T>(path, { ...options, method: 'PUT', body: body ? JSON.stringify(body) : undefined }),
};

/** 服务端取数：失败时返回 null 让页面渲染降级提示，而不是整页 500 */
export async function safeGet<T>(path: string, revalidate = 60): Promise<T | null> {
  try {
    return await api.get<T>(path, { revalidate });
  } catch (error) {
    console.error(`[api] GET ${path} failed:`, error instanceof Error ? error.message : error);
    return null;
  }
}
