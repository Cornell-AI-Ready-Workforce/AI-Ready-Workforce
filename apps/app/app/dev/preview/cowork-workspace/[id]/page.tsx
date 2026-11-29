import { connection } from "next/server"
import { notFound } from "next/navigation"

import { loadSessionForCandidate } from "@/actions/session"
import { CoworkWorkspaceSession } from "@/components/candidate/cowork/cowork-workspace-session"
import { ViewportGate } from "@/components/candidate/viewport-gate"

export const instant = false

/**
 * Dev-only live harness for the Cowork Workspace surface (WS10 B4 / D26).
 *
 * The content fixture is gone (fixture-free Candidate Workspace): this route
 * renders ONLY live backend state for a seeded session — the same component the
 * real candidate route mounts. It requires `?sessionId=<seeded session>`; the
 * browser must already hold that session's candidate handoff cookies, which
 * `loadSessionForCandidate` verifies against the requested id. A load failure is
 * surfaced explicitly (rule 6 — no fixture fallback). 404s in production via the
 * `dev/preview/layout.tsx` NODE_ENV guard.
 *
 * The `[id]` path segment is a free-form harness label — the session is chosen
 * by `?sessionId`, not the path — kept so the route folder is unchanged.
 */
export default async function CoworkWorkspacePreviewPage({
  searchParams,
}: {
  params: Promise<{ id: string }>
  searchParams: Promise<{ sessionId?: string }>
}) {
  await connection()

  const { sessionId } = await searchParams
  if (!sessionId) notFound()

  const result = await loadSessionForCandidate(sessionId)
  if (result.error || !result.session) {
    // Reuses the approved candidate session-error copy from the real session route
    // (`app/(candidate)/session/[id]/page.tsx`) — not new copy.
    return (
      <div className="flex h-screen items-center justify-center bg-[var(--color-canvas)] p-6">
        <div
          role="alert"
          className="max-w-md rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] px-5 py-4 text-center"
        >
          <h1 className="text-[17px] font-semibold leading-[1.3] text-[var(--color-heading)]">
            Session Unavailable
          </h1>
          <p className="mt-2 text-[15px] leading-[1.5] text-[var(--color-body)]">
            {result.error ?? "This session could not be loaded."}
          </p>
        </div>
      </div>
    )
  }

  return (
    <ViewportGate>
      <CoworkWorkspaceSession session={result.session} />
    </ViewportGate>
  )
}
