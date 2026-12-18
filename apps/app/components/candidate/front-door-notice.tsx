import { buttonVariants } from "@/components/ui/button-variants"
import type { FrontDoorReason } from "@/lib/aiw/front-door"

// Owner-picked copy (2026-08-22): heading only, no body, no "study".
export const REASON_COPY: Record<FrontDoorReason, { heading: string }> = {
  missing_fields: { heading: "Invalid assessment link" },
  unavailable: { heading: "Connection failed" },
  scenario_unavailable: { heading: "This scenario is not available" },
  closed: { heading: "This assessment has ended" },
  rate_limited: { heading: "Too many attempts" },
}

// A notice can carry one way on, under the heading.
export function FrontDoorNotice({ heading, link }: { heading: string; link?: { href: string; label: string } }) {
  return (
    <main
      data-page="study-front-door"
      className="flex min-h-screen items-center justify-center bg-[var(--color-canvas)] px-4 py-8 text-[var(--color-heading)]"
    >
      <div className="flex w-full max-w-md flex-col gap-3 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] p-8 text-center shadow-[var(--shadow-ambient)]">
        <h1 className="text-[22px] font-medium leading-[1.25] tracking-[-0.012em] text-[var(--color-heading)]">
          {heading}
        </h1>
        {/* A plain anchor, not next/link: a Next link prefetches when it comes
            into view, and on an organization host /tryout is a route handler
            that creates a participant on GET. */}
        {link ? (
          <a href={link.href} className={buttonVariants({ variant: "primary", size: "portal", className: "self-center" })}>
            {link.label}
          </a>
        ) : null}
      </div>
    </main>
  )
}
