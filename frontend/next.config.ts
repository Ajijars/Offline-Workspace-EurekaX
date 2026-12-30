import type { NextConfig } from "next";

const backendUrl = process.env.BACKEND_URL || "http://localhost:8000";

const nextConfig: NextConfig = {
  // Required by frontend/Dockerfile (COPY .next/standalone)
  output: "standalone",

  /**
   * Proxy API + WebSocket requests to the FastAPI backend during development.
   * In production, configure a reverse proxy (nginx, etc.) instead.
   */
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${backendUrl}/api/:path*`,
      },
      {
        source: "/ws/:path*",
        destination: `${backendUrl}/ws/:path*`,
      },
    ];
  },

  // Increase server-side timeout for proxied requests.
  // Default is 30s which causes 504 errors for Ollama model loading.
  serverExternalPackages: [],
  experimental: {
    proxyTimeout: 600_000, // 10 minutes — matches backend Ollama read timeout
  },
};

export default nextConfig;
