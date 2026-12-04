// Effect policy (single source of truth; the lint failure points here).
//
// No ad-hoc `useEffect`. Do not use Effects for ordinary React data flow:
// derive render values inline; run user-caused work in event handlers or
// Server Actions; use explicit data owners for fetching; and use keyed
// remounting for reset semantics. Direct `useEffect` is allowed only inside
// a narrowly named hook that synchronizes with an external system
// (browser/DOM APIs, timers, subscriptions, third-party widgets) and
// provides complete cleanup. A true mount/unmount lifecycle may use the
// shared `useMountEffect`; reactive synchronization must use a named hook
// with exhaustive dependencies. The allowlist below must shrink in the same
// commit whenever an Effect is removed; additions, increases, stale entries,
// repurposing, or moving an Effect into another component are forbidden.
// Owner exception, 2026-09-07: use-candidate-telemetry synchronizes document
// visibility and window focus during a running attempt, with listener/timer cleanup.

import { readdirSync, readFileSync } from "node:fs"
import { dirname, extname, relative, resolve } from "node:path"
import { fileURLToPath, pathToFileURL } from "node:url"

import ts from "typescript"

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url))
const APP_DIR = resolve(SCRIPT_DIR, "..")
const SOURCE_EXTENSIONS = new Set([".js", ".jsx", ".ts", ".tsx"])
const IGNORED_DIRECTORIES = new Set([
  ".next",
  ".next-qa",
  ".next-verify",
  "__tests__",
  "private-tests",
  "build",
  "next-prod-demo",
  "node_modules",
  "out",
])

// Exact allowlist of reviewed external-synchronization hooks. Any addition,
// increase, or stale entry fails lint so an Effect cannot be repurposed later.
export const DIRECT_USE_EFFECT_ALLOWLIST = {
  "hooks/use-capped-refresh-polling.ts": 1,
  "hooks/use-candidate-telemetry.ts": 1,
  "hooks/use-mount-effect.ts": 1,
}

function scriptKindFor(fileName) {
  switch (extname(fileName)) {
    case ".js":
      return ts.ScriptKind.JS
    case ".jsx":
      return ts.ScriptKind.JSX
    case ".tsx":
      return ts.ScriptKind.TSX
    default:
      return ts.ScriptKind.TS
  }
}

export function countDirectUseEffectCalls(sourceText, fileName = "source.tsx") {
  const sourceFile = ts.createSourceFile(
    fileName,
    sourceText,
    ts.ScriptTarget.Latest,
    true,
    scriptKindFor(fileName),
  )
  const effectBindings = new Set()
  const reactBindings = new Set()

  for (const statement of sourceFile.statements) {
    if (!ts.isImportDeclaration(statement) || statement.moduleSpecifier.text !== "react") continue
    const clause = statement.importClause
    if (!clause) continue
    if (clause.name) reactBindings.add(clause.name.text)
    const bindings = clause.namedBindings
    if (bindings && ts.isNamespaceImport(bindings)) {
      reactBindings.add(bindings.name.text)
      continue
    }
    if (!bindings || !ts.isNamedImports(bindings)) continue
    for (const element of bindings.elements) {
      const importedName = element.propertyName?.text ?? element.name.text
      if (importedName === "useEffect") effectBindings.add(element.name.text)
    }
  }

  let count = 0
  const visit = (node) => {
    if (ts.isCallExpression(node)) {
      const expression = node.expression
      if (ts.isIdentifier(expression) && effectBindings.has(expression.text)) {
        count += 1
      } else if (
        ts.isPropertyAccessExpression(expression) &&
        ts.isIdentifier(expression.expression) &&
        reactBindings.has(expression.expression.text) &&
        expression.name.text === "useEffect"
      ) {
        count += 1
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sourceFile)
  return count
}

function collectSourceFiles(directory) {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    if (entry.isDirectory()) {
      if (IGNORED_DIRECTORIES.has(entry.name) || entry.name.startsWith(".next-live-")) return []
      return collectSourceFiles(resolve(directory, entry.name))
    }
    const path = resolve(directory, entry.name)
    return SOURCE_EXTENSIONS.has(extname(entry.name)) ? [path] : []
  })
}

export function compareUsageToBaseline(usage, baseline = DIRECT_USE_EFFECT_ALLOWLIST) {
  const violations = []
  for (const [file, count] of Object.entries(usage)) {
    const ceiling = baseline[file]
    if (ceiling === undefined) {
      violations.push(`${file}: ${count} direct useEffect call(s); file is not in the migration baseline`)
      continue
    }
    if (count > ceiling) {
      violations.push(`${file}: ${count} direct useEffect call(s); migration ceiling is ${ceiling}`)
      continue
    }
    if (count < ceiling) {
      violations.push(`${file}: ${count} direct useEffect call(s); reviewed allowance is ${ceiling} (update it with the refactor)`)
    }
  }
  for (const [file, allowance] of Object.entries(baseline)) {
    if (usage[file] === undefined) {
      violations.push(`${file}: 0 direct useEffect call(s); reviewed allowance is ${allowance} (update it with the refactor)`)
    }
  }
  return violations
}

export function scanDirectUseEffectUsage(appDirectory = APP_DIR) {
  return Object.fromEntries(
    collectSourceFiles(appDirectory)
      .map((path) => {
        const file = relative(appDirectory, path)
        return [file, countDirectUseEffectCalls(readFileSync(path, "utf8"), file)]
      })
      .filter(([, count]) => count > 0)
      .sort(([left], [right]) => left.localeCompare(right)),
  )
}

export function main() {
  const usage = scanDirectUseEffectUsage()
  const violations = compareUsageToBaseline(usage)
  if (violations.length > 0) {
    console.error(`Direct useEffect guard failed (policy: the header of scripts/check-no-direct-use-effect.mjs):\n${violations.join("\n")}`)
    return 1
  }
  const calls = Object.values(usage).reduce((sum, count) => sum + count, 0)
  console.log(`Direct useEffect guard passed: ${calls} reviewed call(s) across ${Object.keys(usage).length} named hook file(s).`)
  return 0
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  process.exitCode = main()
}
