"use client"

import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"

/** Single-choice segmented control (portal register); one option stays pressed. */
export function SegmentedControl<T extends string>({
  label,
  options,
  value,
  onValueChange,
  small = false,
}: {
  label: string
  options: readonly { value: T; label: string; disabled?: boolean }[]
  value: T
  onValueChange: (value: T) => void
  small?: boolean
}) {
  return (
    <ToggleGroup
      aria-label={label}
      value={[value]}
      onValueChange={(next) => {
        const picked = next.find((item) => item !== value) as T | undefined
        if (picked) onValueChange(picked)
      }}
      variant="segmented"
      size={small ? "portal-sm" : "portal"}
      className="shrink-0 overflow-hidden rounded-[var(--radius-control)] border border-[var(--color-border-strong)]"
    >
      {options.map((option) => (
        <ToggleGroupItem key={option.value} value={option.value} disabled={option.disabled}>
          {option.label}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  )
}
