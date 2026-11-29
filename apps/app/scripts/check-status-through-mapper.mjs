// Status-display policy (WS17 R2 — single source of truth for status chips).
//
// Every entity status must render through the shared mapper in
// `lib/aiw/status-display.ts` (+ the <StatusBadge> primitive), which owns the
// fixed semantic tones and the plain labels. Backend status strings are NEVER
// rendered verbatim (WS17 L3), and an unrecognized value takes the mapper's
// honest fallback rather than a silent default (AGENTS.md).
//
// This guard flags the raw-status-render anti-patterns that bypass the mapper:
//   1. humanizeKey(<expr>.<statusField>)      — humanizing a status for display
//   2. <expr>.<statusField>.replace(          — underscore-humanizing a status
//   3. >{<expr>.<statusField>}                — a status field as a JSX child
//
// The allowlist below is the set of KNOWN-REMAINING raw renders for distinct
// status enums not yet given a mapper (deferred follow-up). Like the Effect
// guard, it may only SHRINK: migrate a site through the mapper and drop its
// entry. Additions, increases, or stale entries fail the guard.

import { readdirSync, readFileSync } from "node:fs"
import { extname, relative, resolve } from "node:path"
import { dirname } from "node:path"
import { fileURLToPath, pathToFileURL } from "node:url"

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url))
const APP_DIR = resolve(SCRIPT_DIR, "..")
const SOURCE_EXTENSIONS = new Set([".ts", ".tsx"])
const IGNORED_DIRECTORIES = new Set([
  ".next",
  ".next-qa",
  ".next-verify",
  "__tests__",
  "private-tests",
  "__mocks__",
  "build",
  "next-prod-demo",
  "node_modules",
  "out",
])

// Files that own the status vocabulary itself, plus generic primitives.
const IGNORED_FILES = new Set([
  "lib/aiw/status-display.ts",
  "components/ui/status-badge.tsx",
])

const STATUS_FIELD = "(?:status|session_status|review_status|launch_status|run_status|audit_chain_status)"

const ANTIPATTERNS = [
  // humanizeKey(x.status)
  new RegExp(`humanizeKey\\(\\s*[\\w.$?![\\]]*\\.${STATUS_FIELD}\\b`),
  // x.status.replace(  /  x.status.toLowerCase().replace(
  new RegExp(`\\.${STATUS_FIELD}\\b[\\w.()/,\\s]*\\.replace\\(`),
  // >{ x.status }   (a status property rendered as a JSX child)
  new RegExp(`>\\s*\\{[^{}]*\\b\\w+\\.${STATUS_FIELD}\\b[^{}]*\\}`),
]

// KNOWN-REMAINING raw renders (distinct enums awaiting their own mapper).
// Shrink-only. Value = number of flagged lines in that file.
export const STATUS_RAW_RENDER_ALLOWLIST = {
}

export function countRawStatusRenders(sourceText) {
  let count = 0
  for (const line of sourceText.split("\n")) {
    if (ANTIPATTERNS.some((re) => re.test(line))) count += 1
  }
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

export function scanRawStatusRenders(appDirectory = APP_DIR) {
  return Object.fromEntries(
    collectSourceFiles(appDirectory)
      .map((path) => [relative(appDirectory, path), path])
      .filter(([file]) => !IGNORED_FILES.has(file))
      .map(([file, path]) => [file, countRawStatusRenders(readFileSync(path, "utf8"))])
      .filter(([, count]) => count > 0)
      .sort(([left], [right]) => left.localeCompare(right)),
  )
}

export function compareUsageToBaseline(usage, baseline = STATUS_RAW_RENDER_ALLOWLIST) {
  const violations = []
  for (const [file, count] of Object.entries(usage)) {
    const ceiling = baseline[file]
    if (ceiling === undefined) {
      violations.push(`${file}: ${count} raw status render(s) bypassing the status mapper; route them through lib/aiw/status-display.ts`)
      continue
    }
    if (count > ceiling) {
      violations.push(`${file}: ${count} raw status render(s); allowlisted ceiling is ${ceiling}`)
      continue
    }
    if (count < ceiling) {
      violations.push(`${file}: ${count} raw status render(s); allowance is ${ceiling} (lower it with the migration)`)
    }
  }
  for (const [file, allowance] of Object.entries(baseline)) {
    if (usage[file] === undefined) {
      violations.push(`${file}: 0 raw status render(s); allowance is ${allowance} (remove the stale allowlist entry)`)
    }
  }
  return violations
}

export function main() {
  const usage = scanRawStatusRenders()
  const violations = compareUsageToBaseline(usage)
  if (violations.length > 0) {
    console.error(`Status mapper guard failed:\n${violations.join("\n")}`)
    return 1
  }
  const total = Object.values(usage).reduce((sum, count) => sum + count, 0)
  console.log(`Status mapper guard passed: ${total} allowlisted raw render(s) across ${Object.keys(usage).length} file(s) pending migration.`)
  return 0
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  process.exitCode = main()
}
