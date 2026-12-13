import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  outputFileTracingRoot: process.cwd(),
  // Self-contained server for the Docker image (web/Dockerfile).
  output: "standalone",
};

export default nextConfig;
