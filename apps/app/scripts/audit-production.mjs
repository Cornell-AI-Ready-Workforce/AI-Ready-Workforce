import { execFileSync } from "node:child_process"
import { readFileSync } from "node:fs"
import { dirname, resolve } from "node:path"
import { fileURLToPath, pathToFileURL } from "node:url"

export const REQUIRED_NEXT_POSTCSS_VERSION = "8.5.15"

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url))
const APP_DIR = resolve(SCRIPT_DIR, "..")

export function runAudit() {
  try {
    const output = execFileSync("npm", ["audit", "--omit=dev", "--json"], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    })
    return JSON.parse(output)
  } catch (error) {
    const stdout = typeof error.stdout === "string" ? error.stdout : ""
    if (!stdout.trim()) {
      throw error
    }
    return JSON.parse(stdout)
  }
}

export function readJson(path) {
  return JSON.parse(readFileSync(path, "utf8"))
}

export function parseSemver(version) {
  const match = String(version).match(/^(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$/)
  if (!match) {
    throw new Error(`Invalid semantic version: ${version}`)
  }
  return match.slice(1, 4).map((part) => Number.parseInt(part, 10))
}

export function compareSemver(left, right) {
  const leftParts = parseSemver(left)
  const rightParts = parseSemver(right)
  for (let index = 0; index < leftParts.length; index += 1) {
    if (leftParts[index] > rightParts[index]) {
      return 1
    }
    if (leftParts[index] < rightParts[index]) {
      return -1
    }
  }
  return 0
}

function requirePostcssVersionAtLeast(version, source) {
  if (!version) {
    throw new Error(`Production npm audit requires ${source} to resolve postcss >=${REQUIRED_NEXT_POSTCSS_VERSION}.`)
  }
  if (compareSemver(version, REQUIRED_NEXT_POSTCSS_VERSION) < 0) {
    throw new Error(
      `Production npm audit requires ${source} to resolve postcss >=${REQUIRED_NEXT_POSTCSS_VERSION}; found ${version}.`,
    )
  }
}

export function assertPostcssOverride({ packageJson, packageLock }) {
  const overrideVersion = packageJson?.overrides?.next?.postcss
  requirePostcssVersionAtLeast(overrideVersion, "package.json overrides.next.postcss")

  const packages = packageLock?.packages ?? {}
  const rootPostcss = packages["node_modules/postcss"]?.version
  requirePostcssVersionAtLeast(rootPostcss, "package-lock.json node_modules/postcss")

  const scopedNextPostcssVersion = packages["node_modules/next/node_modules/postcss"]?.version
  if (scopedNextPostcssVersion) {
    requirePostcssVersionAtLeast(
      scopedNextPostcssVersion,
      "package-lock.json node_modules/next/node_modules/postcss",
    )
  }

  return {
    overrideVersion,
    rootPostcssVersion: rootPostcss,
    scopedNextPostcssVersion: scopedNextPostcssVersion ?? null,
  }
}

export function summarizeVulnerabilities(vulnerabilities) {
  const names = Object.keys(vulnerabilities ?? {})
  if (names.length === 0) {
    return ""
  }
  return names
    .map((name) => {
      const item = vulnerabilities[name]
      const via = Array.isArray(item.via)
        ? item.via
            .map((entry) => (typeof entry === "string" ? entry : entry.title ?? entry.name ?? "advisory"))
          .join(", ")
        : "unknown advisory"
      return `${name} (${item.severity}): ${via}`
    })
    .join("\n")
}

export function main() {
  const override = assertPostcssOverride({
    packageJson: readJson(resolve(APP_DIR, "package.json")),
    packageLock: readJson(resolve(APP_DIR, "package-lock.json")),
  })
  console.log(
    `Production npm audit override check passed: next postcss override pins ${override.overrideVersion}.`,
  )

  const report = runAudit()
  const vulnerabilities = report.vulnerabilities ?? {}
  const names = Object.keys(vulnerabilities)

  if (names.length > 0) {
    const summary = summarizeVulnerabilities(vulnerabilities)
    console.error(`Production npm audit found ${names.length} vulnerable package(s):\n${summary}`)
    return 1
  }

  console.log("Production npm audit passed: no production dependency vulnerabilities.")
  return 0
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  process.exitCode = main()
}
