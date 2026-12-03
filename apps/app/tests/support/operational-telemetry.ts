import { expect } from "e2e"

type EvidenceJob = { jobType: string; status: string; traceParent: string | null }

export type OperationalTelemetryReceipt = {
  ready: boolean
  missing: string[]
  privacyViolations: string[]
  jobs: Array<{
    jobType: string
    traceId: string
    apiRequestLinked: boolean
    workerExecutions: number
    providerCalls: number
    databaseQueries: number
    completionQueries: number
    queueSeconds: number
  }>
  timings: Array<{ jobType: string; operation: string; count: number; seconds: number }>
  providerRequired: boolean
}

// Unlike the in-process telemetry tests, this receipt requires the real API and
// worker to export to the same receiver through their normal OTLP settings.
export async function checkOperationalTelemetry(
  sessionId: string,
  evidenceJobs: EvidenceJob[],
  options: { requireProvider?: boolean; forbiddenValues?: string[] } = {},
): Promise<OperationalTelemetryReceipt> {
  const endpoint = process.env.E2E_TELEMETRY_URL ?? "http://127.0.0.1:4319"
  const jobs = evidenceJobs.filter((job) => ["score", "feedback_chat_reply"].includes(job.jobType) && job.status === "completed")
  expect(jobs.length, "The journey completed a score or feedback reply job.").toBeGreaterThan(0)
  expect(jobs.every((job) => job.traceParent !== null), "Every completed journey job captured its API trace parent.").toBe(true)
  let receipt: OperationalTelemetryReceipt | undefined
  await expect.poll(async () => {
    const response = await fetch(new URL("/check", endpoint), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        jobs: jobs.map(({ jobType, traceParent }) => ({ jobType, traceParent })),
        requireProvider: options.requireProvider ?? false,
        forbiddenValues: [sessionId, ...(options.forbiddenValues ?? [])],
      }),
      signal: AbortSignal.timeout(5_000),
    })
    if (!response.ok) throw new Error(`The OTLP collector answered ${response.status}.`)
    receipt = await response.json() as OperationalTelemetryReceipt
    return receipt.privacyViolations.length > 0 ? [] : receipt.missing
  }, { timeout: 45_000, intervals: [500], message: "The real API and worker exported linked spans and duration metrics." }).toEqual([])
  expect(receipt?.privacyViolations, "Operational exports exclude candidate content and identifiers.").toEqual([])
  expect(receipt?.missing, "Every required real-process trace and timing contract passed.").toEqual([])
  return receipt!
}
