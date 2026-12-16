"use client"

import { ChevronRightIcon, MailIcon, SquareArrowOutUpRightIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

import { TITLE_BADGE_CLASS } from "./file-viewer-tabs"
import { SourceView } from "./formats/source-view"
import { IconButton } from "./icon-button"
import type { TaskEmail } from "./task-email"
import { playTaskEmailArrival, type TaskEmailState } from "./use-task-email"

// The email's place in the centred chat, above the assistant row: the reserved
// place, the notification, or the email itself, which takes the chat's height.
export function TaskEmailSlot({ taskEmail }: { taskEmail: TaskEmailState }) {
  const { display, email, artifact, label, slotRef, openWindow, openInViewer } = taskEmail
  const windowShown = display === "window" && artifact
  return (
    <div
      ref={slotRef}
      data-task-email={display}
      className={cn(
        "mx-auto flex w-[calc(100%-80px)] max-w-[720px] flex-col",
        windowShown ? "mt-6 mb-4 min-h-0 flex-1" : "mt-auto mb-6 h-[88px]",
      )}
    >
      {windowShown ? (
        <TaskEmailWindow label={label} onRedirect={(event) => openInViewer(event.detail === 0)}>
          <SourceView artifact={artifact} />
        </TaskEmailWindow>
      ) : (display === "note" || display === "row") && email ? (
        <TaskEmailNote email={email} onOpen={openWindow} />
      ) : null}
    </div>
  )
}

const AVATAR_CLASS =
  "grid size-9 shrink-0 place-items-center rounded-full border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] text-[13px] font-semibold leading-none text-[var(--color-heading)]"

// Step 1: a new email from the task's sender. The whole notification opens it;
// the button is its keyboard and screen-reader control.
function TaskEmailNote({ email, onOpen }: { email: TaskEmail; onOpen: (event: React.MouseEvent) => void }) {
  return (
    <article
      ref={playTaskEmailArrival}
      aria-label={`New email from ${email.sender}: ${email.subject}`}
      onClick={onOpen}
      className="grid h-full cursor-pointer grid-cols-[36px_minmax(0,1fr)_auto] items-center gap-3.5 rounded-[var(--radius-box)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-4 py-3.5 shadow-[var(--shadow-soft)] transition-colors duration-[120ms] hover:border-[var(--color-border-control)]"
    >
      <span className={AVATAR_CLASS} aria-hidden="true">{email.initials}</span>
      <div className="flex min-w-0 flex-col gap-0.5">
        <div className="flex min-w-0 items-center gap-1.5 text-[14px] font-semibold leading-[1.3] text-[var(--color-heading)]">
          <MailIcon className="size-3.5 shrink-0 text-[var(--color-body)]" aria-hidden="true" />
          <span className="truncate">{email.sender}</span>
          <span className="ml-auto shrink-0 whitespace-nowrap pl-2 text-[12px] font-normal text-[var(--color-muted)]">{email.time}</span>
        </div>
        <span className="truncate text-[14px] font-medium leading-[1.35] text-[var(--color-heading)]">{email.subject}</span>
        <span className="truncate text-[13px] leading-[1.35] text-[var(--color-muted)]">{email.snippet}</span>
      </div>
      <Button
        type="button"
        variant="primary"
        onClick={(event) => {
          event.stopPropagation()
          onOpen(event)
        }}
      >
        Open email
      </Button>
    </article>
  )
}

// Step 2: the email in the middle, drawn by the source view the file pane uses.
function TaskEmailWindow({ label, onRedirect, children }: {
  label: string
  onRedirect: (event: React.MouseEvent) => void
  children: React.ReactNode
}) {
  return (
    <article
      aria-label={label}
      className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-[var(--radius-box)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] shadow-[var(--shadow-soft)]"
    >
      <div className="flex shrink-0 items-center gap-2 border-b border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] py-2 pr-2 pl-4">
        <MailIcon className="size-4 shrink-0 text-[var(--color-body)]" aria-hidden="true" />
        <span className="min-w-0 flex-1 truncate text-[14px] font-semibold leading-[1.3] text-[var(--color-heading)]">{label}</span>
        <span className={TITLE_BADGE_CLASS}>Source · read only</span>
        <IconButton
          size={30}
          data-task-email-redirect=""
          icon={<SquareArrowOutUpRightIcon className="size-4" aria-hidden="true" />}
          label={`Open ${label} in the viewer`}
          onClick={onRedirect}
        />
      </div>
      <div className="min-h-0 flex-1">{children}</div>
    </article>
  )
}

// The email after a message went out first: one row at the top of the thread.
export function TaskEmailRow({ taskEmail }: { taskEmail: TaskEmailState }) {
  const { email, label, rowRef, openInViewer } = taskEmail
  if (!email) return null
  return (
    <Button
      ref={rowRef}
      type="button"
      aria-label={`Open ${label} in the viewer`}
      onClick={(event) => openInViewer(event.detail === 0)}
      className="h-11 w-full justify-start gap-2.5 overflow-hidden rounded-[var(--radius-box)] border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] pr-3 pl-3.5 text-left hover:bg-[var(--color-canvas)]"
    >
      <MailIcon className="size-4 text-[var(--color-body)]" aria-hidden="true" />
      <span className="whitespace-nowrap text-[14px] font-semibold leading-[1.3] text-[var(--color-heading)]">{label}</span>
      <span className="min-w-0 flex-1 truncate text-[13px] font-normal leading-[1.3] text-[var(--color-muted)]">{email.subject}</span>
      <ChevronRightIcon className="size-4 text-[var(--color-body)]" aria-hidden="true" />
    </Button>
  )
}
