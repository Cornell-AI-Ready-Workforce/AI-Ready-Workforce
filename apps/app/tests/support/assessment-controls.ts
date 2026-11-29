import { execFile } from "node:child_process"
import { fileURLToPath } from "node:url"
import { promisify } from "node:util"

const run = promisify(execFile)
const REPO_ROOT = fileURLToPath(new URL("../../../../", import.meta.url))
const API_DIR = fileURLToPath(new URL("../../../api", import.meta.url))
// Cap the hold while the test runner remains alive.
const MAX_HOLD_MS = 25_000

// The control arm's Task 1 reflection needs a two-attempt run; the public
// generator-smoke family has one attempt. two_attempt_manifest.py derives the
// two-attempt copy and returns its repository-relative manifest path.
export async function twoAttemptManifest(): Promise<string> {
  const { stdout } = await run("uv", ["run", "--no-sync", "python", "apps/app/tests/support/two_attempt_manifest.py"], { cwd: REPO_ROOT })
  return stdout.trim()
}

// The scoring worker of this checkout's stack: `-m app.workers.main` with
// apps/api as its working directory. Other checkouts' workers are untouched.
async function stackWorkerPids(): Promise<number[]> {
  const { stdout } = await run("pgrep", ["-f", "app[.]workers[.]main"]).catch(() => ({ stdout: "" }))
  const pids: number[] = []
  for (const pid of stdout.split("\n").filter(Boolean).map(Number)) {
    const cwd = await run("lsof", ["-a", "-p", String(pid), "-d", "cwd", "-Fn"]).catch(() => ({ stdout: "" }))
    if (cwd.stdout.split("\n").includes(`n${API_DIR}`)) pids.push(pid)
  }
  return pids
}

// Holds the scoring worker so a submitted score job waits in the queue, as it
// does behind a busy worker. The returned function releases it; the hold also
// ends on its own after MAX_HOLD_MS. Scoring itself is unchanged.
export async function holdScoringWorker(): Promise<() => void> {
  const roots = await stackWorkerPids()
  if (roots.length === 0) throw new Error(`No scoring worker runs from ${API_DIR}; start the E2E stack from this checkout.`)
  const stopped = new Set<number>()
  let released = false
  const release = () => {
    released = true
    clearTimeout(timer)
    let failure: unknown
    for (const pid of [...stopped].reverse()) {
      try { process.kill(pid, "SIGCONT"); stopped.delete(pid) }
      catch (error) {
        if ((error as NodeJS.ErrnoException).code === "ESRCH") stopped.delete(pid)
        else failure = error
      }
    }
    if (failure) throw failure
  }
  const timer = setTimeout(release, MAX_HOLD_MS)
  const stop = (pid: number) => {
    if (released) throw new Error("Scoring worker hold expired during process discovery.")
    if (stopped.has(pid)) return
    try { process.kill(pid, "SIGSTOP"); stopped.add(pid) }
    catch (error) { if ((error as NodeJS.ErrnoException).code !== "ESRCH") throw error }
  }
  try {
    // Freeze supervisors before discovering their multiprocessing scoring children.
    for (const pid of roots) stop(pid)
    const { stdout } = await run("ps", ["-axo", "pid=,ppid="])
    const processes = stdout.trim().split("\n").map((row) => row.trim().split(/\s+/).map(Number))
    const descendants = new Set(roots)
    for (const parent of descendants) {
      for (const [pid, ppid] of processes) if (ppid === parent) descendants.add(pid)
    }
    for (const pid of descendants) stop(pid)
    return release
  } catch (error) {
    release()
    throw error
  }
}
