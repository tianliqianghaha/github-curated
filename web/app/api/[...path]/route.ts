/**
 * API 反向代理（运行时求值）。
 *
 * 为什么不用 next.config 的 rewrites：
 * output:'standalone' 构建时会把 rewrites 序列化进 required-server-files.json，
 * 那时 API_INTERNAL_BASE 还没有值，会被固化成 localhost:8000，容器里必然连不上。
 * Route Handler 在每次请求时才读环境变量，部署期改地址不用重新构建。
 */
import { NextRequest, NextResponse } from 'next/server';

export const dynamic = 'force-dynamic';

function target(): string {
  return (process.env.API_INTERNAL_BASE || 'http://localhost:8000').replace(/\/$/, '');
}

// 逐跳头由本层连接决定，转发会破坏 keep-alive / 压缩协商
const STRIP_REQUEST_HEADERS = new Set([
  'host', 'connection', 'keep-alive', 'transfer-encoding',
  'upgrade', 'proxy-connection', 'accept-encoding', 'content-length',
]);
const STRIP_RESPONSE_HEADERS = new Set([
  'connection', 'keep-alive', 'transfer-encoding', 'content-encoding', 'content-length',
]);

async function proxy(request: NextRequest, path: string[]): Promise<Response> {
  const search = request.nextUrl.search;
  const url = `${target()}/${path.join('/')}${search}`;

  const headers = new Headers();
  request.headers.forEach((value, key) => {
    if (!STRIP_REQUEST_HEADERS.has(key.toLowerCase())) headers.set(key, value);
  });

  const hasBody = !['GET', 'HEAD'].includes(request.method);

  try {
    const response = await fetch(url, {
      method: request.method,
      headers,
      body: hasBody ? await request.arrayBuffer() : undefined,
      redirect: 'manual',
      cache: 'no-store',
    });

    const outHeaders = new Headers();
    response.headers.forEach((value, key) => {
      if (!STRIP_RESPONSE_HEADERS.has(key.toLowerCase())) outHeaders.set(key, value);
    });

    return new NextResponse(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers: outHeaders,
    });
  } catch (error) {
    console.error(`[proxy] ${request.method} ${url} failed:`, error);
    return NextResponse.json(
      { detail: 'upstream API unreachable', target: url },
      { status: 502 },
    );
  }
}

type Ctx = { params: { path: string[] } };

export const GET = (request: NextRequest, { params }: Ctx) => proxy(request, params.path);
export const POST = (request: NextRequest, { params }: Ctx) => proxy(request, params.path);
export const PUT = (request: NextRequest, { params }: Ctx) => proxy(request, params.path);
export const PATCH = (request: NextRequest, { params }: Ctx) => proxy(request, params.path);
export const DELETE = (request: NextRequest, { params }: Ctx) => proxy(request, params.path);
export const HEAD = (request: NextRequest, { params }: Ctx) => proxy(request, params.path);
