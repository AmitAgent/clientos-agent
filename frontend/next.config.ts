import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // 15F: a self-contained server in .next/standalone for the container image.
  output: "standalone",
  poweredByHeader: false,
};

export default nextConfig;
