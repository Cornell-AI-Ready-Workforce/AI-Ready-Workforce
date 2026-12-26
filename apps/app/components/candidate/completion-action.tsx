import { buttonVariants } from "@/components/ui/button-variants"
import type { AssessmentDebrief } from "@/lib/aiw/types"

// Completion / panel-return surface stays the LAST section on the page (owner
// placement, 2026-08-25): the completion action follows the whole report and
// the terminal confirmation. A valid redirect is the only completion action shown.
export function CompletionAction({ redirectUrl, code }: { redirectUrl: string | null; code: AssessmentDebrief["completion_code"] }) {
  if (redirectUrl) {
    return (
      <a href={redirectUrl} target="_self" className={`w-fit ${buttonVariants({ variant: "primary" })}`}>
        Finish the survey
      </a>
    )
  }
  if (!code) return null
  return (
    <div className="flex flex-col gap-2 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] px-6 py-5">
      <span className="text-[12px] font-medium uppercase tracking-[0.14em] text-[var(--color-muted)]">
        Completion code
      </span>
      <p className="text-[15px] leading-[1.5] text-[var(--color-body)]">
        Go back to the survey tab and answer the final questions. That&apos;s what confirms you
        finished.
      </p>
      <code
        aria-label="Completion code"
        className="w-fit rounded-[var(--radius-control)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-3 py-2 font-mono text-[22px] font-semibold tracking-[0.12em] tabular-nums text-[var(--color-heading)]"
      >
        {code}
      </code>
      <p className="text-[14px] leading-[1.5] text-[var(--color-muted)]">
        If the survey tab is gone, paste this code into the study page instead.
      </p>
    </div>
  )
}
