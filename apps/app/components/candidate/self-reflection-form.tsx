"use client"

import { useRef, useState, type ReactNode } from "react"
import { flushSync } from "react-dom"

import { submitSelfReflectionAction } from "@/actions/assessment-runs"
import { useHydrated } from "@/hooks/use-hydrated"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import type { BonusReminderVariant, SelfReflectionAnswers, SelfReflectionStatus } from "@/lib/aiw/types"

export const REFLECTION_LEAD = "Task 1 is done. Before Task 2, take a moment on how you worked with the AI assistant: what went well, and what you’d do differently."
export const IMPROVEMENT_BONUS_REMINDER = "Reminder: You are eligible to earn a $2 bonus if you improve your overall score on the second task. Take this opportunity to think about how to achieve this."
// WS22 spec §4 (L25): shown when the shown Task 1 overall is 5.
export const KEEP_BONUS_REMINDER = "Reminder: You are eligible to earn a $2 bonus if you keep your overall score of 5 on the second task. Take this opportunity to think about how to achieve this."
const BONUS_PHRASE = "$2 bonus"

// The reminder text with the bonus amount emphasized; the string constants
// stay the single source of each sentence.
export function ImprovementBonusReminder({ variant = "improve" }: { variant?: BonusReminderVariant }) {
  const [before, after] = (variant === "keep" ? KEEP_BONUS_REMINDER : IMPROVEMENT_BONUS_REMINDER).split(BONUS_PHRASE)
  return (
    <>
      {before}
      <strong className="font-semibold underline">{BONUS_PHRASE}</strong>
      {after}
    </>
  )
}

const MAX_LENGTH = 2500
// Each box needs at least this many characters after trimming; the backend
// enforces the same floor.
const MIN_LENGTH = 100
// The counter is noise until the limit is in sight; it appears only near it.
const COUNTER_THRESHOLD = 2000

// ADR 0026 D103: two boxes, not one pair per dimension.
const FIELDS = [
  { name: "did_well", label: "What you did well" },
  { name: "improve_next", label: "What to improve next" },
] as const

type ReflectionField = (typeof FIELDS)[number]["name"]

const BLANK_FIELD_ERROR = "Required."
const SHORT_FIELD_ERROR = "At least 100 characters."
const RECORD_FAILED_ERROR = "Your reflection couldn’t be saved. Try again."

type Draft = Partial<Record<ReflectionField, string>>

function fieldId(field: ReflectionField): string {
  return `reflection-${field}`
}

function draftStorageKey(sessionId: string): string {
  return `aiw-self-reflection-${sessionId}`
}

// Read once through a lazy state initializer — never an Effect. Every access is
// guarded: a blocked or absent sessionStorage just means the candidate starts
// with empty boxes.
function readDraft(sessionId: string): Draft {
  try {
    const raw = window.sessionStorage.getItem(draftStorageKey(sessionId))
    if (!raw) return {}
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== "object") return {}
    return Object.fromEntries(
      Object.entries(parsed as Record<string, unknown>).filter(
        (entry): entry is [string, string] => typeof entry[1] === "string",
      ),
    )
  } catch {
    return {}
  }
}

function writeDraft(sessionId: string, draft: Draft): void {
  try {
    window.sessionStorage.setItem(draftStorageKey(sessionId), JSON.stringify(draft))
  } catch {
    // Best-effort: a blocked sessionStorage only costs draft recovery.
  }
}

function clearDraft(sessionId: string): void {
  try {
    window.sessionStorage.removeItem(draftStorageKey(sessionId))
  } catch {
    // Same: nothing downstream depends on the removal succeeding.
  }
}

const EMPTY_DRAFT: Draft = {}

export interface ReflectionFormState {
  recorded: boolean
  recordedStatus: SelfReflectionStatus | null
  /** The boxes under the minimum, in page order; none once the server holds the answers. */
  shortFields: readonly (typeof FIELDS)[number][]
  /**
   * L282: the page checks every gap before it records anything, so it flags the
   * short boxes itself. Shows each one's error; `focusFirst` focuses the first.
   */
  flagShortFields: (focusFirst: boolean) => void
  working: boolean
  error: string | null
  onSubmit: () => Promise<SelfReflectionStatus | null>
}

export function SelfReflectionForm({
  sessionId, recorded: recordedOnLoad, reflection, children,
}: {
  sessionId: string
  recorded: boolean
  reflection: SelfReflectionAnswers | null
  children: (form: ReflectionFormState) => ReactNode
}) {
  const [recordedStatus, setRecordedStatus] = useState<SelfReflectionStatus | null>(null)
  const recorded = recordedOnLoad || recordedStatus !== null
  const recordedAnswers = recordedStatus?.reflection ?? reflection
  const [storedDraft, setDraft] = useState<Draft>(() => (recorded ? {} : readDraft(sessionId)))
  // The server never sees sessionStorage, so the restored draft must not take part in hydration.
  const hydrated = useHydrated()
  const draft = hydrated ? storedDraft : EMPTY_DRAFT
  const [invalidFieldNames, setInvalidFieldNames] = useState<readonly ReflectionField[]>([])
  const [working, setWorking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const invalidFields = new Set(invalidFieldNames)
  const fieldRefs = useRef<Partial<Record<ReflectionField, HTMLTextAreaElement | null>>>({})
  // `working` is a render-cycle behind a synchronous second click, so the
  // re-entry guard is a ref, not the state the button is disabled from.
  const inFlightRef = useRef(false)

  function valueOf(field: ReflectionField): string {
    if (recorded) return recordedAnswers?.[field] ?? ""
    return draft[field] ?? ""
  }

  const shortFields = recorded ? [] : FIELDS.filter((field) => (draft[field.name] ?? "").trim().length < MIN_LENGTH)

  function handleChange(field: ReflectionField, value: string): void {
    const next = { ...storedDraft, [field]: value }
    setDraft(next)
    writeDraft(sessionId, next)
    if (value.trim().length >= MIN_LENGTH && invalidFieldNames.includes(field)) {
      setInvalidFieldNames(invalidFieldNames.filter((name) => name !== field))
    }
  }

  function flagShortFields(focusFirst: boolean): void {
    // Commit the errors before focus moves, so the focused box already carries them.
    flushSync(() => setInvalidFieldNames(shortFields.map((field) => field.name)))
    if (focusFirst && shortFields.length > 0) fieldRefs.current[shortFields[0].name]?.focus()
  }

  async function onSubmit(): Promise<SelfReflectionStatus | null> {
    if (inFlightRef.current || recorded) return recordedStatus
    inFlightRef.current = true
    setWorking(true)
    setError(null)
    const settle = () => {
      inFlightRef.current = false
      setWorking(false)
    }
    try {
      const result = await submitSelfReflectionAction(sessionId, {
        did_well: (draft.did_well ?? "").trim(),
        improve_next: (draft.improve_next ?? "").trim(),
      })
      settle()
      if (!result.ok || !result.status) {
        setError(result.error ?? RECORD_FAILED_ERROR)
        return null
      }
      clearDraft(sessionId)
      setRecordedStatus(result.status)
      return result.status
    } catch {
      settle()
      setError(RECORD_FAILED_ERROR)
      return null
    }
  }

  return (
    <>
      <div className="grid gap-6 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-6 pt-5 pb-6 sm:grid-cols-2 sm:gap-10">
        {FIELDS.map((field) => {
          const id = fieldId(field.name)
          const value = valueOf(field.name)
          const invalid = invalidFields.has(field.name)
          return (
            <div key={field.name} className="flex flex-col gap-2">
              <Label
                htmlFor={id}
                className="text-[12px] font-semibold uppercase tracking-[0.1em] text-[var(--color-heading)]"
              >
                {field.label}
              </Label>
              <Textarea
                id={id}
                className="min-h-32 border-[var(--color-border-control)]"
                ref={(node) => {
                  fieldRefs.current[field.name] = node
                }}
                value={value}
                maxLength={MAX_LENGTH}
                readOnly={recorded}
                aria-invalid={invalid || undefined}
                aria-describedby={invalid ? `${id}-error` : undefined}
                onChange={(event) => handleChange(field.name, event.target.value)}
              />
              {invalid ? (
                <p id={`${id}-error`} className="text-[13px] leading-[1.5] text-[var(--color-ruby)]">
                  {value.trim() ? SHORT_FIELD_ERROR : BLANK_FIELD_ERROR}
                </p>
              ) : null}
              {!recorded && value.length >= COUNTER_THRESHOLD ? (
                <span className="self-end text-[13px] tabular-nums text-[var(--color-body)]">
                  {value.length} / {MAX_LENGTH}
                </span>
              ) : null}
              {!recorded && value.trim().length < MIN_LENGTH ? (
                <span className="self-end text-[13px] tabular-nums text-[var(--color-body)]">
                  {value.trim().length} / {MIN_LENGTH} characters minimum
                </span>
              ) : null}
            </div>
          )
        })}
      </div>
      {/* The render prop binds onSubmit to click handlers; it never invokes it during render. */}
      {/* eslint-disable-next-line react-hooks/refs -- Only the event handler reads the re-entry and focus refs. */}
      {children({ recorded, recordedStatus, shortFields, flagShortFields, working, error, onSubmit })}
    </>
  )
}
