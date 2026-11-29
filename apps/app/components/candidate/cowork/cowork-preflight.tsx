"use client"

import { useState } from "react"

import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Spinner } from "@/components/ui/spinner"
import { formatCandidateTaskPrompt } from "@/lib/aiw/session-preflight"
import type { CandidateSession } from "@/lib/aiw/types"

// Preflight gate for the Cowork Workspace (WS2 finding 2). Every assessment-gated
// endpoint 409s until a candidate_preflight_acknowledged event exists, so the
// workspace can't render the AI Assistant or Submit until the candidate
// acknowledges. This canonical preflight uses the cowork surface's document
// register (--color-* tokens set warm by the (candidate) route group). It acks
// through an events POST (candidate_preflight_acknowledged +
// preflight_completed), wired by the parent via onAcknowledge. The server owns
// the authoritative session_started event.
const CHECKLIST_LABEL = "I've read the overview and I'm ready to begin."

export function CoworkPreflight({
  session,
  onAcknowledge,
}: {
  session: CandidateSession
  onAcknowledge: () => Promise<void>
}) {
  const [checked, setChecked] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function start() {
    if (busy || !checked) {
      return
    }
    setBusy(true)
    setError(null)
    try {
      await onAcknowledge()
      // On success the parent flips to the workspace and this unmounts; leaving
      // busy set keeps the button from flashing back to its idle label.
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not start the task.")
      setBusy(false)
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--color-canvas)] px-4 py-8 text-[var(--color-heading)]">
      <div className="w-full max-w-xl overflow-hidden rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] shadow-[var(--shadow-ambient)]">
        <div className="flex flex-col border-b border-[var(--color-border-default)] px-7 py-6">
          <h1 className="text-[25px] font-medium leading-[1.25] tracking-[-0.012em] text-[var(--color-heading)]">
            Before you begin
          </h1>
        </div>

        <div className="flex flex-col gap-6 px-7 py-6">
          <section className="flex flex-col gap-2">
            <h2 className="text-[12px] font-medium uppercase tracking-[0.06em] text-[var(--color-body)]">
              Your task
            </h2>
            <p className="text-[16px] leading-[1.55] text-[var(--color-label)]">
              {formatCandidateTaskPrompt(session.task_prompt)}
            </p>
          </section>

          <section className="flex flex-col gap-2">
            <h2 className="text-[12px] font-medium uppercase tracking-[0.06em] text-[var(--color-body)]">
              Your AI Assistant
            </h2>
            <p className="text-[16px] leading-[1.55] text-[var(--color-label)]">
              An AI Assistant works with you in the workspace. Using it is expected.
            </p>
          </section>

          <label
            htmlFor="cowork-preflight-checklist"
            className="flex cursor-pointer items-start gap-3 rounded-[var(--radius-control)] bg-[var(--color-surface-subtle)] px-4 py-3"
          >
            <Checkbox
              id="cowork-preflight-checklist"
              checked={checked}
              onCheckedChange={() => setChecked((value) => !value)}
              className="mt-0.5 size-5"
            />
            <span className="min-w-0 text-[16px] leading-[1.5] text-[var(--color-label)]">
              {CHECKLIST_LABEL}
            </span>
          </label>

          <div className="flex flex-col gap-2">
            <Button
              type="button"
              variant="primary"
              className="h-11 w-full"
              disabled={!checked || busy}
              onClick={() => void start()}
            >
              {busy ? (
                <>
                  <Spinner className="size-3.5" />
                  Starting…
                </>
              ) : (
                "Start the task"
              )}
            </Button>
            {error ? (
              <p role="alert" className="text-[15px] font-medium text-[var(--color-ruby)]">
                {error}
              </p>
            ) : null}
          </div>
        </div>
      </div>
    </main>
  )
}
