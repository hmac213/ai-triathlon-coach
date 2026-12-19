/** The UI only calls the API. Requests to /api are proxied to FastAPI. */
const api = process.env.COACH_API_URL ?? "http://127.0.0.1:8000";

/** @type {import('next').NextConfig} */
const nextConfig = {
  // A request runs the whole LLM pipeline and can take a few minutes.
  experimental: { proxyTimeout: 600_000 },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${api}/api/:path*` }];
  },
};

export default nextConfig;
