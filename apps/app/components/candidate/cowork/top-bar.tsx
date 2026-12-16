"use client"

import { memo, useRef, useState, type Ref, type RefObject } from "react"
import { Clock, PanelRightIcon, PanelRightCloseIcon, PauseIcon, XIcon } from "lucide-react"

import { BrandMark } from "@/components/brand-mark"
import { ThemeControl } from "@/components/theme-control"
import { useMountEffect } from "@/hooks/use-mount-effect"
import { IconButton } from "./bits"

// Top bar (Cowork Workspace — Build Spec, §"Top bar"). 48px, canvas surface,
// no divider (L609). Brand and project breadcrumb on the left; Files & activity
// toggle on the right. The task title is not repeated here — it heads the left
// task pane.

// The seconds left, read from one clock: the timer chip and the time notice
// both tick from it.
function useSecondsLeft(timeRemainingMinutes: number, timeboxDeadlineAt?: string | null) {
  const [now, setNow] = useState(() => Date.now())
  const parsedDeadline = timeboxDeadlineAt ? Date.parse(timeboxDeadlineAt) : Number.NaN
  const hasDeadline = Number.isFinite(parsedDeadline)
  // The attempt timebox is server-anchored (session_timebox.py anchors at the
  // first server-observed tour termination). While it is still deferred the poll
  // reports no deadline, so the chip shows the full allocation static rather than
  // a client-local countdown; once the poll carries the anchored deadline the
  // chip ticks from server truth. The parent remounts this on the deadline change
  // so it resumes from the anchor the moment it lands.
  const remainingSeconds = hasDeadline
    ? Math.max(0, Math.ceil((parsedDeadline - now) / 1_000))
    : Math.max(0, timeRemainingMinutes * 60)

  useMountEffect(() => {
    if (!hasDeadline || parsedDeadline - Date.now() <= 0) return
    const interval = window.setInterval(() => {
      setNow(Date.now())
      if (parsedDeadline - Date.now() <= 0) window.clearInterval(interval)
    }, 1_000)
    return () => window.clearInterval(interval)
  })
  return { hasDeadline, remainingSeconds }
}

const SessionTimer = memo(function SessionTimer({
  ref,
  timeRemainingMinutes,
  timeboxDeadlineAt,
}: {
  ref: Ref<HTMLSpanElement>
  timeRemainingMinutes: number
  timeboxDeadlineAt?: string | null
}) {
  const { remainingSeconds } = useSecondsLeft(timeRemainingMinutes, timeboxDeadlineAt)
  const minutes = Math.floor(remainingSeconds / 60)
  const seconds = remainingSeconds % 60
  const timerStateClasses = remainingSeconds <= 5 * 60
    ? "border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)]"
    : remainingSeconds <= 10 * 60
      ? "border-[var(--color-warn-bd)] bg-[var(--color-warn-bg)]"
      : "border-transparent bg-[var(--color-surface-card)]"
  const timerAccentClasses = remainingSeconds <= 5 * 60
    ? "text-[var(--color-ruby)]"
    : remainingSeconds <= 10 * 60
      ? "text-[var(--color-warn-fg)]"
      : "text-[var(--color-heading)]"
  // At rest the clock is a quiet marker beside the digits; the warn and ruby
  // states keep the digit colour so the icon carries the same alarm.
  const timerIconClasses = remainingSeconds <= 10 * 60 ? timerAccentClasses : "text-[var(--color-muted)]"

  // The visible MM:SS ticks per second, so it stays out of the accessibility
  // tree; the polite region announces only on whole-minute changes. It takes
  // focus only from code: the time notice's Close moves focus here (L614).
  // Pill inputs (DESIGN.md §4): the fill runs under the border, so the visible
  // edge is the outer edge, and the timer carries the digits' font so the gap
  // measures their line and capitals. gap-1.5, px-2.5 and rounded-full are the
  // fallback where the browser has no lh, cap or :has().
  return (
    <span
      ref={ref}
      tabIndex={-1}
      className={`pill inline-flex h-8 items-center gap-1.5 rounded-full border px-2.5 font-mono text-[14px] font-medium leading-none text-[var(--color-body)] shadow-[var(--shadow-soft)] [--pill-out:0px] [--pill-px:11px] [--pill-py:calc(16px-0.5lh)] ${timerStateClasses}`}
    >
      <Clock aria-hidden="true" data-icon="inline-start" className={`size-[14px] shrink-0 ${timerIconClasses}`} />
      <span
        aria-hidden="true"
        className={`tabular-nums ${timerAccentClasses}`}
      >
        {String(minutes).padStart(2, "0")}:{String(seconds).padStart(2, "0")}
      </span>
      <span aria-live="polite" className="sr-only">
        {`${minutes} minutes remaining`}
      </span>
    </span>
  )
})

const TIME_NOTICE_TEXT = {
  5: "5 minutes left. At 0:00 the task closes and submits your saved work.",
  1: "1 minute left. At 0:00 the task closes and submits your saved work.",
} as const

// L614: a line under the top bar at 5:00 and at 1:00 left, on the same
// server-anchored clock as the chip. No line before the deadline is anchored,
// at 0:00, or once the workspace is read-only. A closed line stays closed until
// the next threshold. While the deadline runs, the status region stays mounted,
// so a screen reader hears each line once, when its text appears; the line never
// takes focus.
const TimeNotice = memo(function TimeNotice({
  timeRemainingMinutes,
  timeboxDeadlineAt,
  workspaceMutable,
  timerRef,
}: {
  timeRemainingMinutes: number
  timeboxDeadlineAt?: string | null
  workspaceMutable: boolean
  timerRef: RefObject<HTMLSpanElement | null>
}) {
  const { hasDeadline, remainingSeconds } = useSecondsLeft(timeRemainingMinutes, timeboxDeadlineAt)
  const [closedThreshold, setClosedThreshold] = useState<1 | 5 | null>(null)
  if (!hasDeadline || !workspaceMutable) return null
  const threshold = remainingSeconds <= 0
    ? null
    : remainingSeconds <= 60 ? 1 : remainingSeconds <= 5 * 60 ? 5 : null
  const shown = threshold !== null && threshold !== closedThreshold ? threshold : null
  return (
    <div
      className={shown
        ? "mx-2 mb-2 flex shrink-0 items-center gap-2 rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] py-1 pr-1 pl-3"
        : "shrink-0"}
    >
      {shown ? <Clock aria-hidden="true" className="size-[14px] shrink-0 text-[var(--color-ruby)]" /> : null}
      <p role="status" aria-live="polite" className="min-w-0 flex-1 text-[13px] text-[var(--color-heading)]">
        {shown ? TIME_NOTICE_TEXT[shown] : null}
      </p>
      {shown ? (
        <IconButton
          label="Close"
          className="text-[var(--color-body)]"
          icon={<XIcon className="size-4" />}
          onClick={() => {
            setClosedThreshold(shown)
            // The button unmounts; keep keyboard focus in the top bar.
            timerRef.current?.focus()
          }}
        />
      ) : null}
    </div>
  )
})

export function TopBar({
  project,
  timeRemainingMinutes,
  timeboxDeadlineAt,
  workspaceMutable,
  panelOpen,
  onTogglePanel,
  filesLocked = false,
  filesButtonRef,
  onPause,
  pauseDisabled = false,
  pausing = false,
  pauseButtonRef,
}: {
  project: string
  timeRemainingMinutes: number | null
  timeboxDeadlineAt?: string | null
  workspaceMutable: boolean
  panelOpen: boolean
  onTogglePanel: () => void
  // The Task 1 tour runs: its anchors are in Files, so Files stays open until
  // the tour ends (L751).
  filesLocked?: boolean
  filesButtonRef?: Ref<HTMLButtonElement>
  // L743: the pause button beside the timer. It shows only while the server
  // deadline runs and the workspace can change.
  onPause?: () => void
  pauseDisabled?: boolean
  pausing?: boolean
  pauseButtonRef?: Ref<HTMLButtonElement>
}) {
  const timerRef = useRef<HTMLSpanElement>(null)
  const showPause = Boolean(onPause && timeboxDeadlineAt && workspaceMutable)
  return (
    <>
      <header className="flex h-12 shrink-0 items-center justify-between bg-[var(--color-canvas)] px-4">
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex shrink-0 items-center gap-2">
            <BrandMark bare className="size-6" />
            <span className="text-[14px] font-medium text-[var(--color-heading)]">
              AI-Ready Workforce
            </span>
          </div>
          {project ? (
            <span
              aria-hidden="true"
              className="h-5 w-px shrink-0 bg-[var(--color-border-default)]"
            />
          ) : null}
          {project ? (
            <nav aria-label="Breadcrumb" className="flex min-w-0 items-center text-[15px]">
              <span className="truncate font-medium text-[var(--color-heading)]">{project}</span>
            </nav>
          ) : null}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {timeRemainingMinutes != null ? (
            <SessionTimer
              ref={timerRef}
              key={`${timeboxDeadlineAt ?? timeRemainingMinutes}`}
              timeRemainingMinutes={timeRemainingMinutes}
              timeboxDeadlineAt={timeboxDeadlineAt}
            />
          ) : null}
          {showPause ? (
            <>
              <span role="status" className="text-[13px] text-[var(--color-muted)] empty:hidden">
                {pausing ? "Pausing…" : null}
              </span>
              <IconButton
                ref={pauseButtonRef}
                size={30}
                className="text-[var(--color-body)]"
                label="Pause timer"
                disabled={pauseDisabled}
                onClick={onPause}
                icon={<PauseIcon className="size-4" />}
              />
            </>
          ) : null}
          {timeRemainingMinutes != null ? (
            <span
              aria-hidden="true"
              className="h-4 w-px shrink-0 bg-[var(--color-border-default)]"
            />
          ) : null}
          <ThemeControl />
          <IconButton
            ref={filesButtonRef}
            size={30}
            className="text-[var(--color-body)]"
            label={panelOpen ? "Hide Files" : "Files"}
            aria-expanded={panelOpen}
            disabled={filesLocked}
            onClick={onTogglePanel}
            icon={
              panelOpen ? (
                <PanelRightCloseIcon className="size-4" />
              ) : (
                <PanelRightIcon className="size-4" />
              )
            }
          />
        </div>
      </header>
      {timeRemainingMinutes != null ? (
        <TimeNotice
          key={`${timeboxDeadlineAt ?? timeRemainingMinutes}`}
          timeRemainingMinutes={timeRemainingMinutes}
          timeboxDeadlineAt={timeboxDeadlineAt}
          workspaceMutable={workspaceMutable}
          timerRef={timerRef}
        />
      ) : null}
    </>
  )
}
