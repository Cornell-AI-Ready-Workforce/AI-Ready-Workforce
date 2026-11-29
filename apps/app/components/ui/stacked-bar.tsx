import { cn } from "@/lib/utils"

// Below this share a segment is too narrow for its number; the caller's
// legend and the accessible label still carry it.
const INLINE_VALUE_SHARE = 0.1

interface StackedBarSegment {
  key: string
  value: number
  /** Fill and text colour classes. */
  className: string
}

/** One horizontal part-to-whole bar; zero segments draw nothing. */
function StackedBar({ label, segments }: { label: string; segments: StackedBarSegment[] }) {
  const total = segments.reduce((sum, segment) => sum + segment.value, 0)
  return (
    <div role="img" aria-label={label} className="flex h-[22px] min-w-0 gap-0.5">
      {segments
        .filter((segment) => segment.value > 0)
        .map((segment) => (
          <span
            key={segment.key}
            aria-hidden="true"
            style={{ flexGrow: segment.value }}
            className={cn(
              "flex min-w-0 basis-0 items-center justify-center overflow-hidden text-[12px] font-medium tabular-nums first:rounded-l-[4px] last:rounded-r-[4px]",
              segment.className,
            )}
          >
            {segment.value / total >= INLINE_VALUE_SHARE ? segment.value : null}
          </span>
        ))}
    </div>
  )
}

export { StackedBar, type StackedBarSegment }
