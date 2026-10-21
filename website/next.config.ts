import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  serverExternalPackages: ["better-sqlite3"],
  reactStrictMode: true,
  outputFileTracingIncludes: {
    "*": ["./migrations/**/*"],
  },
};

export default nextConfig;
