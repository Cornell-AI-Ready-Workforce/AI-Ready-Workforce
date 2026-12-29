// Non-component portal exports, kept out of portal-page.tsx so that file
// exports only components (Fast Refresh).

/**
 * Portal table skin for the shared Table primitive: 15 px headers, 12 px row
 * padding with no side padding, 16 px column gap, accent-tint row hover.
 * `data-empty` cells and `data-total` rows take the mock's empty and total styles.
 */
export const portalTableClassName = [
  "text-portal-body",
  "[&_tr]:border-0 [&_tr:hover]:bg-transparent",
  "[&_th]:h-auto [&_th]:border-b [&_th]:border-[var(--color-border-default)] [&_th]:px-0 [&_th]:py-3 [&_th]:text-portal-small [&_th]:font-normal [&_th]:text-[var(--color-label)]",
  "[&_td]:border-b [&_td]:border-[var(--color-border-default)] [&_td]:px-0 [&_td]:py-3 [&_td]:whitespace-normal",
  "[&_th+th]:pl-4 [&_td+td]:pl-4",
  "[&_tbody_tr:last-child_td]:border-b-0 [&_tbody_tr:hover_td]:bg-[var(--color-accent-tint)]",
  "[&_td[data-empty]]:p-6 [&_td[data-empty]]:text-center [&_td[data-empty]]:text-[var(--color-body)]",
  "[&_tr[data-total]_td]:border-t-2 [&_tr[data-total]_td]:text-portal-small [&_tr[data-total]_td]:text-[var(--color-body)]",
].join(" ")

/**
 * Fixed column widths, so the tables of one page share their column lines. The
 * header cells set the widths; a long name breaks inside its own column.
 */
export const portalFixedTableClassName = "min-w-[920px] table-fixed [&_td]:[overflow-wrap:anywhere]"

/** Equal row height for tables where only some rows hold a button. */
export const portalEvenRowsClassName = "[&_td]:h-[57px]"

// Cells wrap by default (as in the mock); numbers and dates stay on one line.
// `!` outranks the table's descendant `[&_td]` rule.

/** Numeric cell alignment. */
export const numericCellClassName = "text-right tabular-nums whitespace-nowrap!"

/** Date cell. */
export const dateCellClassName = "tabular-nums whitespace-nowrap!"

export function formatCount(value: number): string {
  return value.toLocaleString("en-US")
}

const DATE = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" })

/** API timestamp as "Sep 30, 2026" (UTC). */
export function formatDate(iso: string): string {
  return DATE.format(new Date(iso))
}

const DATE_TIME_PARTS = { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" } as const
const DATE_TIME = new Intl.DateTimeFormat("en-US", { ...DATE_TIME_PARTS, timeZone: "UTC" })

/** API timestamp as "Oct 7, 2026, 2:20 PM UTC", for the end of a link. */
export function formatDateTime(iso: string): string {
  return `${DATE_TIME.format(new Date(iso))} UTC`
}

/**
 * API timestamp as "Jan 11, 2027, 11:14 PM EST" in the reader's time zone. Use it only for
 * content that first renders after an action in the browser: the server has another time zone.
 */
export function formatLocalDateTime(iso: string): string {
  return new Date(iso).toLocaleString("en-US", { ...DATE_TIME_PARTS, timeZoneName: "short" })
}

export function formatScore(value: number): string {
  return value.toFixed(1)
}

/** Whole percent; a share above zero but below 1 percent is "<1%". */
export function formatPercent(part: number, whole: number): string {
  if (!whole) return "—"
  // Twelve digits drop the division's rounding error: 0.0007 of 0.07 is 1 percent.
  const percent = Number(((part / whole) * 100).toPrecision(12))
  return percent > 0 && percent < 1 ? "<1%" : `${Math.round(percent)}%`
}

/** "2 tasks · 60 min"; a scenario without a time limit shows "—". */
export function taskMeta(taskCount: number, minutes: number | null): string {
  return `${taskCount} task${taskCount === 1 ? "" : "s"} · ${minutes === null ? "—" : `${minutes} min`}`
}

/** "60 min", or "—" when the scenario has no time limit. */
export function formatMinutes(minutes: number | null): string {
  return minutes === null ? "—" : `${minutes} min`
}
