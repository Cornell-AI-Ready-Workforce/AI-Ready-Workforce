import { type ReactNode } from "react"

import { Badge } from "@/components/ui/badge"
import { Spinner } from "@/components/ui/spinner"
import { cn } from "@/lib/utils"
import { TONE_TO_BADGE_VARIANT, type StatusDisplay } from "@/lib/aiw/status-display"

/**
 * Renders a resolved {@link StatusDisplay} from the shared status mapper
 * (`lib/aiw/status-display.ts`). Static tones render as a {@link Badge};
 * the "running" tone renders a spinner + named verb (deterministic label, no
 * animated dots) so every async op shows a job-running state. Unknown values
 * render an honest `?`-marked chip disclosing the raw value. See DESIGN.md §4.
 *
 * `icon` is an optional leading glyph (e.g. a flagged-item marker) for the
 * static-badge form; the running form always shows its spinner.
 */
export function StatusBadge({
  display,
  icon,
  size,
  className,
}: {
  display: StatusDisplay
  icon?: ReactNode
  size?: "default" | "portal"
  className?: string
}) {
  if (display.tone === "running") {
    return (
      <span
        role="status"
        className={cn(
          "inline-flex items-center gap-1.5 whitespace-nowrap text-[14px] text-[var(--color-body)]",
          className,
        )}
      >
        <Spinner aria-hidden="true" className="size-3" />
        {display.label}
      </span>
    )
  }

  return (
    <Badge
      variant={TONE_TO_BADGE_VARIANT[display.tone]}
      size={size}
      className={className}
      title={display.unknown && display.raw ? `Unknown status (${display.raw})` : undefined}
    >
      {icon}
      {display.unknown ? <span aria-hidden="true">?&nbsp;</span> : null}
      {display.label}
      {display.unknown && display.raw ? (
        <span className="sr-only">Unknown status: {display.raw}</span>
      ) : null}
    </Badge>
  )
}
