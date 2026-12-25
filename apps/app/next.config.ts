import type { NextConfig } from "next";
import { orgBaseDomain } from "./lib/org-host";

const distDir = process.env.AIW_NEXT_DIST_DIR?.trim() || ".next";
const tsconfigPath = process.env.AIW_NEXT_TSCONFIG_PATH?.trim() || "tsconfig.json";
const appBaseDomain = process.env.AIW_APP_BASE_DOMAIN?.trim().toLowerCase();

const expectedTsconfigByDistDir: Record<string, string> = {
  ".next": "tsconfig.json",
  "next-prod-demo": "tsconfig.next-prod-demo.json",
};

const expectedTsconfigPath = expectedTsconfigByDistDir[distDir];
if (distDir !== ".next" && !process.env.AIW_NEXT_TSCONFIG_PATH?.trim()) {
  throw new Error(`AIW_NEXT_TSCONFIG_PATH is required when AIW_NEXT_DIST_DIR=${distDir}`);
}
if (expectedTsconfigPath && tsconfigPath !== expectedTsconfigPath) {
  throw new Error(
    `AIW_NEXT_TSCONFIG_PATH=${tsconfigPath} does not match AIW_NEXT_DIST_DIR=${distDir}; expected ${expectedTsconfigPath}`,
  );
}

const nextConfig: NextConfig = {
  agentRules: false,
  cacheComponents: true,
  partialPrefetching: true,
  reactCompiler: true,
  experimental: {
    // `next dev` would write its own upgrade block into apps/app/AGENTS.md.
    agentUpgrade: false,
    // A new worktree starts from the main checkout's Turbopack cache instead of a cold compile.
    turbopackSeedCacheFromWorktree: true,
    instantInsights: {
      validationLevel: "manual-warning",
    },
  },
  allowedDevOrigins: [
    "127.0.0.1",
    "0.0.0.0",
    ...(appBaseDomain ? [...new Set([appBaseDomain, `*.${appBaseDomain}`, `*.${orgBaseDomain(appBaseDomain)}`])] : []),
  ],
  devIndicators: false,
  // Launch and employee-link URLs carry a token: keep them out of the dev request log.
  logging: { incomingRequests: { ignore: [/^\/assessment\/start(?:\?|$)/, /^\/l\//] } },
  distDir,
  // architecture/source-html-v1.md § Rendering: no frame may navigate to a URL,
  // so a source frame never reaches the network. Every route, because a
  // client-side transition keeps the first document and its policy. Only
  // frame-src: a srcdoc frame inherits this policy, and source scripts must run.
  headers: async () => [
    { source: "/(.*)", headers: [{ key: "Content-Security-Policy", value: "frame-src 'none'" }] },
  ],
  output: "standalone",
  typescript: {
    tsconfigPath,
  },
};

export default nextConfig;
