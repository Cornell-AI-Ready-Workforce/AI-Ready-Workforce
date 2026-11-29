// `npm run test:e2e`: the Chromium run, then the WebKit step for the journeys
// tagged cross-browser (L635). Extra arguments reach both runs; when they name
// journey files, the WebKit step runs only the files tagged cross-browser.
import { spawnSync } from "node:child_process"
import { readFileSync } from "node:fs"

const run = (command, args, env = {}) => {
  const { status } = spawnSync(command, args, { stdio: "inherit", env: { ...process.env, ...env } })
  if (status !== 0) process.exit(status ?? 1)
}

const args = process.argv.slice(2)
const files = args.filter((arg) => arg.endsWith(".e2e.ts"))
const flags = args.filter((arg) => !files.includes(arg))
const crossBrowser = files.filter((file) => readFileSync(file, "utf8").includes('"cross-browser"'))
const base = ["run", "--workers", "1", "--exclude-tag", "live", ...flags]

run("node", ["tests/support/require-webkit.mjs"])
run("e2e", [...base, ...(files.length ? files : ["tests/"])])
if (files.length && !crossBrowser.length) process.exit(0)
run("e2e", [...base, "--target", "webkit", "--tag", "cross-browser", ...(files.length ? crossBrowser : ["tests/"])], { E2E_CROSS_BROWSER: "1" })
