import { connection } from "next/server"

export const instant = false

// The reason only selects fixed copy; no URL text is rendered.
function copyFor(reason: string | undefined): { heading: string; body: string } {
  if (reason === "not_found") {
    return {
      heading: "This session couldn’t be found",
      body: "We couldn’t open a session from this link. Contact your facilitator for a new invitation.",
    }
  }
  // Mock-up 6c, After A: the API refused the launch (409), so a new link from
  // the same run would fail the same way.
  if (reason === "not_ready") {
    return { heading: "This assessment can’t start yet", body: "Contact your facilitator." }
  }
  return { heading: "This link has expired or been used", body: "Contact your facilitator for a new invitation." }
}

// Branded expired/used-link page (ADR 0014 D39). The candidate session-start
// route redirects here (server-side) instead of returning a raw `{detail}` JSON
// error when a participant link can no longer open its session. Warm candidate
// register is applied by the (candidate) route-group layout.
//
export default async function LinkUnavailablePage({
  searchParams,
}: {
  searchParams: Promise<{ reason?: string }>
}) {
  await connection()

  const { reason } = await searchParams
  const { heading, body } = copyFor(reason)

  return (
    <main
      data-page="link-unavailable"
      className="flex min-h-screen items-center justify-center bg-[var(--color-canvas)] px-4 py-8 text-[var(--color-heading)]"
    >
      <div className="flex w-full max-w-md flex-col gap-3 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] p-8 text-center shadow-[var(--shadow-ambient)]">
        <h1 className="text-[22px] font-medium leading-[1.25] tracking-[-0.012em] text-[var(--color-heading)]">
          {heading}
        </h1>
        <p className="text-[16px] leading-[1.55] text-[var(--color-body)]">{body}</p>
      </div>
    </main>
  )
}
