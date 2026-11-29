import { SparklesIcon } from "lucide-react"

// The avatar, name and time over an assistant reply and an AI change card. The
// running row has no time yet.
export function AssistantHeader({ name, time }: { name: string; time?: string }) {
  return (
    <div className="flex items-center gap-2">
      <span className="inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-[var(--color-accent-tint)]">
        <SparklesIcon className="size-[14px] text-[var(--color-accent)]" aria-hidden="true" />
      </span>
      <span className="text-[14px] font-semibold text-[var(--color-heading)]">{name}</span>
      {time ? <span className="text-[13px] tabular-nums text-[var(--color-muted)]">{time}</span> : null}
    </div>
  )
}
