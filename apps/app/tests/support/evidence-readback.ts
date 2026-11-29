import { execFile } from "node:child_process"
import { fileURLToPath } from "node:url"
import path from "node:path"

const REPO_ROOT = fileURLToPath(new URL("../../../../", import.meta.url))
const READBACK_SCRIPT = path.join(REPO_ROOT, "apps/app/tests/support/evidence_readback.py")

export type EvidenceOptions = {
  expectStarterPrompt?: boolean
  expectFinalView?: boolean
  expectDeck?: boolean
  expectedChoice?: { question: string; text: string; optionId: string; description: string }
  expectedManualText?: string
  expectedSubmittedText?: string
  expectModelLinks?: boolean
}

export type EvidenceJob = { jobType: string; status: string; traceParent: string | null }
export type EvidenceSummary = {
  exportKinds: ["raw", "derived"]
  archiveMembersChecked: number
  eventCount: number
  workspaceModelCalls: number
  scoringModelCalls: number
  toolInvocations: number
  submittedDeliverables: number
  jobs: EvidenceJob[]
}

// The Python reader uses the seed helper's local env/authentication. Only
// counts and trace parents cross the process boundary; content and tokens do not.
export function verifyEvidence(sessionId: string, options: EvidenceOptions = {}): Promise<EvidenceSummary> {
  // Match qa_stack.sh before Python loads the demo environment's database URL.
  const databaseUrl = process.env.AIW_DATABASE_URL ?? process.env.QA_DATABASE_URL
    ?? `postgresql+psycopg://${encodeURIComponent(process.env.AIW_RUNTIME_ROLE ?? "aiw_app")}:${encodeURIComponent(process.env.AIW_RUNTIME_PASSWORD ?? "aiw_app")}@127.0.0.1:${process.env.QA_DATABASE_PORT ?? "55433"}/aiw`
  return new Promise((resolve, reject) => {
    execFile("uv", ["run", "--no-sync", "python", READBACK_SCRIPT, sessionId, JSON.stringify(options)],
      { cwd: REPO_ROOT, timeout: 170_000, env: { ...process.env, AIW_DATABASE_URL: databaseUrl } }, (error, stdout, stderr) => {
        if (error) {
          reject(new Error(stderr.trim().split("\n").at(-1) || "Evidence readback process failed."))
          return
        }
        try {
          resolve(JSON.parse(stdout) as EvidenceSummary)
        } catch {
          reject(new Error("Evidence readback returned no JSON summary."))
        }
      })
  })
}
