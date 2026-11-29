"use client"

import { useState, useSyncExternalStore, type ReactNode } from "react"
import { ChevronDownIcon } from "lucide-react"

import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import type { CandidateWorkspaceConversationActiveTurn, CandidateWorkspaceConversationItem } from "@/lib/aiw/types"
import { cn } from "@/lib/utils"

// The assistant turn's progress block, in the thread where the reply appears
// (L530). A header button names the current step and the turn time; it opens a
// timeline with one row per step. The thread's polite live region announces
// only the header words: every ticking time is aria-hidden, and the timeline
// does not announce.

// One model call or one tool call. In a running turn the current step is the
// last one, with ended_at null.
export type TurnStep = CandidateWorkspaceConversationActiveTurn["progress"]["steps"][number]
// The conversation item a turn leaves when it ends.
export type AssistantTurnItem = Extract<CandidateWorkspaceConversationItem, { kind: "assistant_turn" }>

type Step = { kind: TurnStep["kind"]; label: string; startedMs: number; endedMs: number | null }

// Server timestamps feed every time shown here. An invalid one breaks the
// contract, so the block fails loudly instead of showing NaN.
function finiteMs(ms: number, field: string): number {
  if (!Number.isFinite(ms)) throw new Error(`Turn progress has an invalid ${field}`)
  return ms
}

function parseStep(step: TurnStep): Step {
  return {
    kind: step.kind,
    label: step.kind === "tool" ? step.label : (step.heading ?? "Thinking"),
    startedMs: finiteMs(Date.parse(step.started_at), "step started_at"),
    endedMs: step.ended_at === null ? null : finiteMs(Date.parse(step.ended_at), "step ended_at"),
  }
}

// Clock skew can put an end before its start; show 0, not a negative time.
function spanSeconds(startedMs: number, endedMs: number): number {
  return Math.max(0, (endedMs - startedMs) / 1000)
}

// "Ns" under a minute, else "Nm Ns".
function formatTurnDuration(seconds: number): string {
  const whole = Math.round(seconds)
  return whole < 60 ? `${whole}s` : `${Math.floor(whole / 60)}m ${whole % 60}s`
}

// Tool calls usually take a fraction of a second, so they keep one decimal;
// model calls show whole seconds.
function formatStepDuration(step: Step, endedMs: number): string {
  const seconds = spanSeconds(step.startedMs, endedMs)
  return step.kind === "tool" ? `${seconds.toFixed(1)}s` : `${Math.round(seconds)}s`
}

// One 1 s clock per block. The header total and the running model row read it,
// so their times change together. The interval runs only while a time shows:
// the first reader starts it and the last one stops it.
type Ticker = { subscribe: (onTick: () => void) => () => void; now: () => number }

function createTicker(): Ticker {
  let now = Date.now()
  let timer: ReturnType<typeof setInterval> | undefined
  const readers = new Set<() => void>()
  const tick = () => {
    // Nondecreasing: a backward system-clock change must not shrink a time.
    now = Math.max(now, Date.now())
    for (const reader of readers) reader()
  }
  return {
    subscribe(onTick) {
      readers.add(onTick)
      if (readers.size === 1) timer = setInterval(tick, 1000)
      return () => {
        readers.delete(onTick)
        if (readers.size === 0) clearInterval(timer)
      }
    },
    now: () => now,
  }
}

// The time after a label: aria-hidden so the live region never reads a tick.
function HiddenTime({ children }: { children: ReactNode }) {
  return <span aria-hidden="true"> · {children}</span>
}

// A leaf, so a tick re-renders one span, not the block.
function ElapsedTime({ ticker, startedMs }: { ticker: Ticker; startedMs: number }) {
  const now = useSyncExternalStore(ticker.subscribe, ticker.now, ticker.now)
  return <HiddenTime>{Math.max(0, Math.floor((now - startedMs) / 1000))}s</HiddenTime>
}

function TimelineRow({ current, last, children }: { current: boolean; last: boolean; children: ReactNode }) {
  return (
    <li
      aria-current={current ? "step" : undefined}
      className={cn("relative pl-[18px]", last ? null : "pb-2", current && "text-[var(--color-label)]")}
    >
      <span
        aria-hidden="true"
        className={cn(
          "absolute left-0.5 top-1.5 size-[7px] rounded-full",
          current
            ? "bg-[var(--color-accent)] shadow-[0_0_0_3px_var(--color-accent-tint)]"
            : "bg-[var(--color-border-strong)]",
        )}
      />
      {last ? null : (
        <span aria-hidden="true" className="absolute -bottom-0.5 left-[5px] top-4 w-px bg-[var(--color-border-default)]" />
      )}
      {children}
    </li>
  )
}

// startedAt is the start of this attempt: the client's Send or Retry, then the
// server's start once a poll names the turn.
function liveHeader(ticker: Ticker, startedAt: number, current: Step | null): { words: string; time: ReactNode } {
  return {
    words: current?.label ?? "Thinking",
    time: <ElapsedTime ticker={ticker} startedMs={finiteMs(startedAt, "startedAt")} />,
  }
}

function doneHeader(item: AssistantTurnItem): { words: string; time: ReactNode } {
  const total = formatTurnDuration(
    spanSeconds(finiteMs(Date.parse(item.started_at), "started_at"), finiteMs(Date.parse(item.ended_at), "ended_at")),
  )
  if (item.outcome === "completed") return { words: `Worked for ${total}`, time: null }
  return { words: item.outcome === "stopped" ? "Stopped" : "Failed", time: <HiddenTime>{total}</HiddenTime> }
}

// The time after a row's label. A finished step shows its duration. In a live
// turn, the running model step shows its clock; a running tool step shows none,
// because it usually ends within a second. A step that the stop or the failure
// cut off shows the outcome, after its time to the turn's end for a model step.
function rowTime(step: Step, ticker: Ticker, ended: { outcome: AssistantTurnItem["outcome"]; endedMs: number } | null) {
  if (step.endedMs !== null) return ` · ${formatStepDuration(step, step.endedMs)}`
  if (!ended) return step.kind === "model" ? <ElapsedTime ticker={ticker} startedMs={step.startedMs} /> : null
  const outcome = ended.outcome === "failed" ? "failed" : "stopped"
  if (step.kind === "tool") return ` · ${outcome}`
  return ` · ${Math.floor(spanSeconds(step.startedMs, ended.endedMs))}s · ${outcome}`
}

// One element tree for both modes, so the disclosure keeps its open state and
// focus when a live turn ends. The caller keys it by the assistant turn. An
// ended turn lists every step the server recorded, the cut-off ones included,
// so the header stays a button when the live block had rows. Only a turn
// stopped before it started ends with no step; its header is text.
export function TurnProgress(
  props:
    | { mode: "live"; startedAt: number; steps: TurnStep[] }
    | { mode: "done"; item: AssistantTurnItem },
) {
  const [ticker] = useState(createTicker)
  const steps = (props.mode === "live" ? props.steps : props.item.steps).map(parseStep)
  const ended =
    props.mode === "done"
      ? { outcome: props.item.outcome, endedMs: finiteMs(Date.parse(props.item.ended_at), "ended_at") }
      : null
  // Only a live turn has a current step: the last one, still running.
  const last = steps.at(-1)
  const current = !ended && last?.endedMs === null ? last : null
  const rows = ended ? steps : steps.filter((step) => step.endedMs !== null || step === current)
  const rowCount = rows.length
  const { words, time } = props.mode === "live" ? liveHeader(ticker, props.startedAt, current) : doneHeader(props.item)
  const label = (
    <span className="tabular-nums">
      {words}
      {time}
    </span>
  )
  return (
    <Collapsible className="mr-auto flex w-full max-w-[660px] flex-col">
      {rowCount > 0 ? (
        <CollapsibleTrigger className="group inline-flex items-center gap-1.5 self-start rounded-[var(--radius-control)] text-left text-[14px] leading-[1.45] text-[var(--color-body)] outline-none focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]">
          {label}
          <ChevronDownIcon
            aria-hidden="true"
            className="size-3 shrink-0 -rotate-90 transition-transform duration-[120ms] group-data-[panel-open]:rotate-0 motion-reduce:transition-none"
          />
        </CollapsibleTrigger>
      ) : (
        // No step to show yet, or the turn ended with none.
        <p className="self-start text-[14px] leading-[1.45] text-[var(--color-body)]">{label}</p>
      )}
      {rowCount > 0 ? (
        <CollapsibleContent aria-live="off">
          {/* The gap, border and padding sit on this child so the panel's height animates to 0. */}
          <div className="mt-2 rounded-[var(--radius-card)] border border-[var(--color-border-default)] px-3.5 py-2.5 text-[14px] leading-[1.45] text-[var(--color-body)]">
            <ol className="flex flex-col tabular-nums">
              {rows.map((step, index) => (
                // A step has no id: its identity is its position, and the list only grows.
                // react-doctor-disable-next-line react-doctor/no-array-index-as-key
                <TimelineRow key={index} current={step === current} last={index === rowCount - 1}>
                  {step.label}
                  {rowTime(step, ticker, ended)}
                </TimelineRow>
              ))}
            </ol>
          </div>
        </CollapsibleContent>
      ) : null}
    </Collapsible>
  )
}
