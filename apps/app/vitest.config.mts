import { configDefaults, defineConfig } from "vitest/config"
import path from "path"

const nodeTests = [
  "__tests__/{actions,api}/**/*.test.ts",
  "__tests__/app/!(employee-link-routes).test.ts",
  "__tests__/lib/!(theme|operator-client).test.ts",
  "__tests__/lib/aiw/**/*.test.ts",
  "__tests__/config/oxlint-scope-imports.test.ts",
]

export default defineConfig({
  test: {
    exclude: [...configDefaults.exclude, "private-tests/**"],
    globals: true,
    // Files share a worker; vitest.shared-setup.ts restores per-file isolation.
    isolate: false,
    setupFiles: ["./vitest.shared-setup.ts"],
    projects: [
      {
        extends: true,
        test: { name: "node", environment: "node", include: nodeTests },
      },
      {
        extends: true,
        test: {
          name: "dom",
          environment: "jsdom",
          exclude: [...configDefaults.exclude, "private-tests/**", ...nodeTests],
          setupFiles: ["./vitest.shared-setup.ts", "./vitest.setup.ts"],
        },
      },
    ],
    coverage: {
      provider: "v8",
      include: ["{actions,app,components,design,hooks,lib}/**/*.{ts,tsx}", "proxy.ts"],
      exclude: ["**/*.d.ts"],
      reportsDirectory: "../../output/test-coverage/frontend",
      reporter: ["text-summary", "json", "json-summary"],
    },
  },
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname),
      "server-only": path.resolve(import.meta.dirname, "__tests__/__mocks__/server-only.ts"),
    },
  },
})
