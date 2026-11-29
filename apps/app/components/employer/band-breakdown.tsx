import type { ReactNode } from "react"

import { StackedBar } from "@/components/ui/stacked-bar"
import type { DeliverableQualityBandCounts } from "@/lib/aiw/types"
import { cn } from "@/lib/utils"

// Deliverable Quality band counts, one stacked bar per group with a shared
// legend (organization portal dashboard). Bands use the accent
// ramp, darkest for Strong; in dark themes the ramp's lightest step leads
// instead, so Strong keeps the most contrast against the canvas.
const BANDS = [
  {
    key: "strong",
    label: "Strong",
    className: "bg-[var(--color-accent-deep)] text-[var(--color-invert)] dark:bg-[var(--color-accent-mid)]",
  },
  {
    key: "developing",
    label: "Developing",
    className:
      "bg-[var(--color-accent-mid)] text-[var(--color-heading)] dark:bg-[var(--color-accent-deep)] dark:text-[var(--color-invert)]",
  },
  {
    key: "focus",
    label: "Focus area",
    className: "bg-[var(--color-accent-light)] text-[var(--color-heading)]",
  },
  {
    key: "not_yet_observed",
    label: "Not yet observed",
    className: "bg-[var(--color-chart-cat-other)] text-[var(--color-invert)]",
  },
] as const satisfies readonly { key: keyof DeliverableQualityBandCounts; label: string; className: string }[]

export type BandBreakdownRow = {
  label: string
  /** Group size after the label, e.g. "n=42". */
  size?: string
} & ({ counts: DeliverableQualityBandCounts } | { counts: null; hidden: ReactNode })

function BandBar({ label, counts }: { label: string; counts: DeliverableQualityBandCounts }) {
  return (
    <StackedBar
      label={`${label}: ${BANDS.map((band) => `${band.label} ${counts[band.key]}`).join(", ")}`}
      segments={BANDS.map((band) => ({ key: band.key, value: counts[band.key], className: band.className }))}
    />
  )
}

export function BandBreakdown({ rows }: { rows: BandBreakdownRow[] }) {
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-4">
        {rows.map((row) => (
          <div
            key={row.label}
            className="grid grid-cols-[minmax(96px,150px)_minmax(0,1fr)] items-center gap-x-4 gap-y-1.5"
          >
            <span className="text-[15px] text-[var(--color-label)] [overflow-wrap:anywhere]">
              {row.label}
              {row.size ? <span className="tabular-nums text-[var(--color-body)]"> · {row.size}</span> : null}
            </span>
            {row.counts ? <BandBar label={row.label} counts={row.counts} /> : <span>{row.hidden}</span>}
          </div>
        ))}
      </div>
      <ul className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1.5 p-0 text-[14px] text-[var(--color-body)]">
        {BANDS.map((band) => (
          <li key={band.key} className="inline-flex items-center gap-1.5">
            <span aria-hidden="true" className={cn("size-2.5 shrink-0 rounded-[2px]", band.className)} />
            {band.label}
          </li>
        ))}
      </ul>
    </div>
  )
}
