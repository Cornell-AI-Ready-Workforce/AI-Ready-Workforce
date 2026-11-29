// The app modules that check-source-html.mjs renders each source with, loaded
// under plain Node. The modules are TypeScript: Node strips the types, and these
// hooks resolve "@/..." to the app root (tsconfig paths) and retry extensionless
// relative and "@/" specifiers with ".ts". This module needs no browser, so
// __tests__/scripts/source-check-modules.test.mjs loads it in CI.
import { registerHooks } from "node:module"

const APP_ROOT = new URL("../", import.meta.url)

registerHooks({
  resolve(specifier, context, nextResolve) {
    const aliased = specifier.startsWith("@/")
    const target = aliased ? new URL(specifier.slice(2), APP_ROOT).href : specifier
    try {
      return nextResolve(target, context)
    } catch (error) {
      if (error?.code !== "ERR_MODULE_NOT_FOUND" || !(aliased || specifier.startsWith("."))) throw error
      return nextResolve(`${target}.ts`, context)
    }
  },
  load(url, context, nextLoad) {
    return nextLoad(url, url.endsWith(".ts") ? { ...context, format: "module-typescript" } : context)
  },
})

export const { buildSourceSrcdoc } = await import("../components/candidate/cowork/source-frame-document.ts")
export const { SOURCE_FRAME_BRIDGE_SCRIPT } = await import("../components/candidate/cowork/source-frame-bridge-script.ts")
