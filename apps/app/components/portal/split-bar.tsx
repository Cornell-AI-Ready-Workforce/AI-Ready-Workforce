import { cn } from "@/lib/utils"

/** Share bar (DESIGN.md portal register); the leading bar takes the chart color. */
export function SplitBar({
  part,
  whole,
  leading,
  className,
}: {
  part: number
  whole: number
  leading: boolean
  className?: string
}) {
  return (
    <span aria-hidden="true" className={cn("relative block h-[5px]", className)}>
      <span className="absolute inset-x-0 top-0.5 h-px bg-[var(--color-border-default)]" />
      <svg className="absolute inset-0 size-full">
        <rect
          width={`${whole ? (part / whole) * 100 : 0}%`}
          height="5"
          rx="2.5"
          className={leading ? "fill-[var(--color-chart-bar)]" : "fill-[var(--color-border-strong)]"}
        />
      </svg>
    </span>
  )
}
