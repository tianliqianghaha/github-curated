/** @type {import('next').NextConfig} */
const nextConfig = {
  output: 'standalone',
  reactStrictMode: true,
  // 注意：这里不能用 rewrites 做 /api 代理。output:'standalone' 会在构建时把
  // rewrites 固化进 required-server-files.json，那时还读不到 API_INTERNAL_BASE，
  // 会被写死成 localhost:8000。代理改由 app/api/[...path]/route.ts 在运行时处理。
  images: { remotePatterns: [{ protocol: 'https', hostname: '**' }] },
};
export default nextConfig;
