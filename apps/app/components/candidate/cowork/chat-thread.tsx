"use client"

import { CheckIcon, CopyIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { useTransientFlag } from "@/hooks/use-transient-flag"

import type { CoworkMessage, CoworkQuestionOption } from "@/lib/aiw/cowork-workspace"
import type {
  CandidateWorkspaceConversationAssistantFailureItem,
  CandidateWorkspaceConversationChangeSetItem,
} from "@/lib/aiw/types"

import { AssistantHeader } from "./assistant-header"
import { SourceChip } from "./attach-sources"
import { InlineChangeSetCard, type ChangedArtifactLabel } from "./inline-change-set-card"
import { IconButton } from "./bits"
import { ContextSelectionSurface, type AddWorkspaceContext } from "./context-selection"
import { messageDomId } from "./dom-ids"
import { TurnProgress, type AssistantTurnItem, type TurnStep } from "./turn-progress"
import { Prose } from "@/components/ui/prose"

// Center chat thread (Cowork Workspace — Build Spec, §"Center
// · chat thread"). User turns are right-aligned plain text; assistant turns are
// left-aligned with an avatar/name/timestamp header, a .prose body, and a
// Copy message action. Every item's text wraps with
// overflow-wrap: anywhere, set once on the thread's column: a long link breaks
// inside itself only when it cannot fit on a line, and its full width does not
// widen an item past the column. A message is as wide as its content, up to
// 660 px and never wider than the column, so a wide table in a reply scrolls
// inside its own box, a long attached file name shortens, and the conversation
// never scrolls sideways.

// A message and the sources sent with it (L346).
export type CoworkThreadMessage = CoworkMessage & { attachedArtifactIds?: string[] }

function UserMessage({
  message,
  artifactById,
}: {
  message: CoworkThreadMessage
  artifactById?: ReadonlyMap<string, ChangedArtifactLabel>
}) {
  // A file the workspace no longer lists has no name to show, so it is skipped.
  const attached = (message.attachedArtifactIds ?? []).flatMap((artifactId) => {
    const file = artifactById?.get(artifactId)
    return file ? [{ artifactId, file }] : []
  })
  return (
    <div
      id={messageDomId(message.id)}
      className="ml-auto flex max-w-[min(660px,100%)] flex-col items-end gap-1"
    >
      <span className="text-[12px] font-medium text-[var(--color-muted)]">
        You
      </span>
      {attached.length > 0 ? (
        <div role="group" aria-label="Attached sources" className="flex max-w-full flex-wrap justify-end gap-1.5">
          {attached.map(({ artifactId, file }) => <SourceChip key={artifactId} file={file} />)}
        </div>
      ) : null}
      <div className="whitespace-pre-wrap rounded-[var(--radius-sheet)] bg-[var(--color-surface-subtle)] px-4 py-2.5 text-[16px] leading-[1.5] tabular-nums text-[var(--color-label)]">
        {message.body}
      </div>
    </div>
  )
}

function AssistantMessage({
  message,
  assistantName,
  onQuestionAnswer,
  onAddContext,
  answeredOptionId,
  responding,
}: {
  message: CoworkMessage
  assistantName: string
  onQuestionAnswer?: (questionMessageId: string, option: CoworkQuestionOption) => void
  onAddContext?: AddWorkspaceContext
  answeredOptionId?: string | null
  responding: boolean
}) {
  const [copied, markCopied] = useTransientFlag(1600)

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(message.body)
      markCopied()
    } catch {
      // Clipboard blocked — leave the icon unchanged.
    }
  }

  return (
    <div id={messageDomId(message.id)} className="mr-auto flex max-w-[min(660px,100%)] flex-col gap-2">
      <AssistantHeader name={assistantName} time={message.createdAt} />

      {onAddContext ? (
        <ContextSelectionSurface
          source={{
            sourceKind: "assistant_message",
            sourceId: message.id,
            sourceRevisionId: null,
            sourceText: message.body,
            textNodeId: "message-body",
            selectionMode: "plain",
          }}
          onAdd={onAddContext}
        >
          <Prose body={message.body} />
        </ContextSelectionSurface>
      ) : <Prose body={message.body} />}

      {message.assistantQuestion ? (
        <div role="group" aria-label="Answer options" className="flex flex-col gap-2">
          {message.assistantQuestion.options.map((option) => {
            const selected = answeredOptionId === option.id
            return (
              <Button
                key={option.id}
                type="button"
                variant={selected ? "dark" : "neutral"}
                aria-pressed={selected}
                disabled={answeredOptionId !== undefined || responding || !onQuestionAnswer}
                onClick={() => onQuestionAnswer?.(message.id, option)}
                className="h-auto w-full justify-start whitespace-normal px-3 py-2 text-left"
              >
                <span className="flex min-w-0 flex-col items-start gap-0.5">
                  <span className="text-[15px] leading-[1.35]">{option.label}</span>
                  {option.description ? (
                    <span className={selected ? "text-[14px] font-normal leading-[1.35] text-[var(--color-invert)]/75" : "text-[14px] font-normal leading-[1.35] text-[var(--color-body)]"}>
                      {option.description}
                    </span>
                  ) : null}
                </span>
              </Button>
            )
          })}
        </div>
      ) : null}

      <div className="flex items-center gap-1">
        <IconButton
          label={copied ? "Copied" : "Copy message"}
          onClick={copy}
          icon={copied ? <CheckIcon className="size-[14px]" /> : <CopyIcon className="size-[14px]" />}
        />
      </div>
    </div>
  )
}

function AssistantFailure({
  item,
  onRetry,
  retrying,
}: {
  item: CandidateWorkspaceConversationAssistantFailureItem
  onRetry?: (item: CandidateWorkspaceConversationAssistantFailureItem) => void
  retrying: boolean
}) {
  return (
    <div
      id={`assistant-failure-${item.assistant_turn_id}`}
      role="alert"
      className="mr-auto max-w-[660px] rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] px-4 py-3"
    >
      <p className="text-[12px] font-semibold uppercase tracking-[0.07em] text-[var(--color-ruby)]">
        Response unavailable
      </p>
      <p className="mt-1 text-[15px] leading-[1.45] text-[var(--color-heading)]">
        The AI Assistant couldn’t respond.
      </p>
      {item.can_retry ? (
        <Button
          type="button"
          variant="dark"
          disabled={!onRetry || retrying}
          onClick={() => onRetry?.(item)}
          className="mt-3"
        >
          {retrying ? "Retrying…" : "Retry"}
        </Button>
      ) : (
        <p className="mt-2 text-[14px] text-[var(--color-body)]">Retry requested.</p>
      )}
    </div>
  )
}

// The running turn's progress block. assistantTurnId is null until a poll names the turn.
export type CoworkLiveTurnRenderItem = {
  kind: "live_turn"
  assistantTurnId: string | null
  startedAt: number
  steps: TurnStep[]
}

export type CoworkConversationRenderItem =
  | { kind: "message"; message: CoworkThreadMessage }
  | AssistantTurnItem
  | CoworkLiveTurnRenderItem
  | CandidateWorkspaceConversationChangeSetItem
  | CandidateWorkspaceConversationAssistantFailureItem

export type CoworkAssistantTransportFailure = {
  requestMessageId: string
  retryOfAssistantTurnId: string | null
}

export function ChatThread({
  items,
  assistantName,
  responding = false,
  onQuestionAnswer,
  onAssistantFailureRetry,
  assistantTransportFailure,
  onAssistantTransportRetry,
  retryingAssistantTurnId,
  artifactById,
  onArtifactOpen,
  onAddContext,
  lead,
}: {
  items: CoworkConversationRenderItem[]
  assistantName: string
  responding?: boolean
  onQuestionAnswer?: (questionMessageId: string, option: CoworkQuestionOption) => void
  onAssistantFailureRetry?: (item: CandidateWorkspaceConversationAssistantFailureItem) => void
  assistantTransportFailure?: CoworkAssistantTransportFailure | null
  onAssistantTransportRetry?: (failure: CoworkAssistantTransportFailure) => void
  retryingAssistantTurnId?: string | null
  artifactById?: ReadonlyMap<string, ChangedArtifactLabel>
  onArtifactOpen?: (artifactId: string, title: string, trigger: HTMLButtonElement) => void
  onAddContext?: AddWorkspaceContext
  // Shown above the first item, in the thread's column.
  lead?: React.ReactNode
}) {
  const answersByQuestionId = new Map(
    items.flatMap((item) =>
      item.kind === "message" && item.message.questionAnswer
        ? [[item.message.questionAnswer.questionMessageId, item.message.questionAnswer] as const]
        : [],
    ),
  )
  const transportFailureTurnId = assistantTransportFailure
    ? `transport:${assistantTransportFailure.requestMessageId}:${assistantTransportFailure.retryOfAssistantTurnId ?? "initial"}`
    : null
  return (
    <div className="mx-auto flex w-full max-w-[800px] flex-col gap-5 px-10 py-6 wrap-anywhere" aria-live="polite">
      {lead}
      {items.map((item) => {
        if (item.kind === "message") {
          const message = item.message
          return message.role === "user" ? (
            <UserMessage key={message.id} message={message} artifactById={artifactById} />
          ) : (
            <AssistantMessage
              key={message.id}
              message={message}
              assistantName={assistantName}
              onQuestionAnswer={onQuestionAnswer}
              onAddContext={onAddContext}
              answeredOptionId={answersByQuestionId.get(message.id)?.selectedOptionId}
              responding={responding}
            />
          )
        }
        // A turn's block keeps one key from running to ended, so React keeps
        // the same block, open state and focus included (L530). The prefix
        // keeps it apart from the failure card, which the turn id also keys.
        if (item.kind === "live_turn") {
          return (
            <TurnProgress
              key={`turn-progress-${item.assistantTurnId ?? "unnamed"}`}
              mode="live"
              startedAt={item.startedAt}
              steps={item.steps}
            />
          )
        }
        if (item.kind === "assistant_turn") {
          return <TurnProgress key={`turn-progress-${item.assistant_turn_id}`} mode="done" item={item} />
        }
        if (item.kind === "change_set") {
          return (
            <InlineChangeSetCard
              key={item.changeset.changeset_id}
              item={item}
              assistantName={assistantName}
              artifactById={artifactById}
              onArtifactOpen={onArtifactOpen}
            />
          )
        }
        // Once a retry has started for this failed turn, the retry's progress
        // block is the working indicator — drop the failed turn's error card
        // until (and unless) the retry fails and a fresh failure receipt returns.
        if (responding && retryingAssistantTurnId === item.assistant_turn_id) return null
        return (
          <AssistantFailure
            key={item.assistant_turn_id}
            item={item}
            onRetry={onAssistantFailureRetry}
            retrying={retryingAssistantTurnId === item.assistant_turn_id}
          />
        )
      })}
      {assistantTransportFailure &&
      !(responding && retryingAssistantTurnId === transportFailureTurnId) ? (
        <AssistantFailure
          item={{
            kind: "assistant_failure",
            stream_position: Number.MAX_SAFE_INTEGER,
            occurred_at: "",
            request_message_id: assistantTransportFailure.requestMessageId,
            assistant_turn_id: transportFailureTurnId!,
            error_code: "assistant_turn_transport_unavailable",
            can_retry: true,
          }}
          onRetry={() => onAssistantTransportRetry?.(assistantTransportFailure)}
          retrying={retryingAssistantTurnId === transportFailureTurnId}
        />
      ) : null}
    </div>
  )
}
