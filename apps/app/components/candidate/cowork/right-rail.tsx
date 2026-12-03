"use client"

import { CheckIcon, ChevronDownIcon, FolderIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Progress } from "@/components/ui/progress"
import { cn } from "@/lib/utils"
import {
  artifactBasename,
  type CoworkArtifact,
  type CoworkProgressStep,
} from "@/lib/aiw/cowork-workspace"

import { SOURCE_DRAG_TYPE } from "./attach-sources"
import { Eyebrow } from "./bits"
import { FileTypeIcon } from "./ext-chip"
import { preloadFileViewerPane } from "./load-file-viewer-pane"

function StepCircle({ step, index }: { step: CoworkProgressStep; index: number }) {
  if (step.state === "done") {
    return (
      <span className="inline-flex size-5 shrink-0 items-center justify-center rounded-full bg-[var(--color-success)] text-[var(--color-invert)]">
        <CheckIcon className="size-[11px]" strokeWidth={2.5} />
      </span>
    )
  }
  if (step.state === "active") {
    return (
      <span className="cowork-step-pulse inline-flex size-5 shrink-0 items-center justify-center rounded-full border-2 border-[var(--color-accent)] bg-[var(--color-surface-card)]">
        <span className="size-[7px] rounded-full bg-[var(--color-accent)]" />
      </span>
    )
  }
  return (
    <span className="inline-flex size-5 shrink-0 items-center justify-center rounded-full border border-[var(--color-border-strong)] bg-[var(--color-surface-card)]">
      <span className="font-mono text-[11px] tabular-nums text-[var(--color-muted)]">{index + 1}</span>
    </span>
  )
}

function StepLabel({ step }: { step: CoworkProgressStep }) {
  if (step.state === "active") {
    return (
      <span className="flex flex-col gap-0.5">
        <span className="text-[15px] font-medium leading-[1.3] text-[var(--color-heading)]">{step.label}</span>
        {step.detail ? (
          <span className="font-mono text-[12px] tabular-nums text-[var(--color-accent)]">running · {step.detail}</span>
        ) : null}
      </span>
    )
  }
  return (
    <span className={cn("text-[15px] leading-[1.3] text-[var(--color-body)]", step.state === "done" && "line-through")}>
      {step.label}
    </span>
  )
}

function StepRow({ step, index, onStepClick }: { step: CoworkProgressStep; index: number; onStepClick?: (targetId: string) => void }) {
  const linkable = Boolean(step.messageId && onStepClick)
  const content = <><StepCircle step={step} index={index} /><StepLabel step={step} /></>
  const className = "flex min-h-8 w-full items-start gap-3 py-1 text-left"
  return linkable ? (
    <Button
      type="button"
      onClick={() => onStepClick?.(step.messageId!)}
      className={cn(className, "h-auto justify-start whitespace-normal rounded-[var(--radius-control)] border-transparent bg-transparent px-0 hover:bg-[var(--color-accent-tint)]")}
    >
      {content}
    </Button>
  ) : <div className={className}>{content}</div>
}

function AssistantProgress({ steps, onStepClick }: { steps: CoworkProgressStep[]; onStepClick?: (targetId: string) => void }) {
  const total = steps.length
  const done = steps.filter((step) => step.state === "done").length
  return (
    <section className="flex flex-col gap-3 px-3 py-4">
      <div className="flex items-center justify-between gap-2 px-2">
        <Eyebrow>Progress</Eyebrow>
        <span className="text-[12px] tabular-nums text-[var(--color-muted)]">{done} / {total}</span>
      </div>
      <Progress
        value={Math.round((done / total) * 100)}
        aria-label="Progress"
        className="w-full [&_[data-slot=progress-track]]:h-1.5 [&_[data-slot=progress-track]]:rounded-[var(--radius-pill)] [&_[data-slot=progress-track]]:bg-[var(--color-surface-sunken)] [&_[data-slot=progress-indicator]]:bg-[var(--color-accent)]"
      />
      <div className="flex flex-col" aria-live="polite">
        {steps.map((step, index) => <StepRow key={step.id} step={step} index={index} onStepClick={onStepClick} />)}
      </div>
    </section>
  )
}

function ArtifactRow({
  artifact,
  onArtifactOpen,
}: {
  artifact: CoworkArtifact
  onArtifactOpen?: (artifactId: string, title: string, trigger: HTMLButtonElement) => void
}) {
  const artifactId = artifact.artifactId
  const displayName = artifactBasename(artifact.name)
  const isSource = artifact.status === "source" || artifact.status === "read_only"
  // Only a `source` file can be attached; the backend refuses `read_only`.
  const attachableId = artifact.status === "source" ? artifactId : undefined
  return (
    <div className="flex min-h-10 items-center gap-2 rounded-[var(--radius-control)]">
      <Button
        type="button"
        variant="quiet"
        id={artifactId ? `workspace-artifact-${artifactId}` : undefined}
        aria-label={`Open ${displayName}`}
        disabled={!artifactId || !onArtifactOpen}
        onClick={(event) => {
          if (artifactId) onArtifactOpen?.(artifactId, artifact.name, event.currentTarget)
        }}
        onPointerEnter={preloadFileViewerPane}
        onFocus={preloadFileViewerPane}
        // A source dragged onto the composer is attached to the next message (L346).
        draggable={Boolean(attachableId)}
        onDragStart={(event) => {
          if (!attachableId) return
          event.dataTransfer.setData(SOURCE_DRAG_TYPE, attachableId)
          event.dataTransfer.effectAllowed = "copy"
        }}
        className="h-auto min-h-9 min-w-0 flex-1 items-center justify-start gap-2.5 whitespace-normal rounded-[var(--radius-control)] px-2 py-1.5 text-left disabled:opacity-70"
      >
        <FileTypeIcon ext={artifact.ext} deck={artifact.deck} className="mt-0 text-[var(--color-muted)]" />
        <span className="min-w-0 flex-1">
          <span className="block wrap-anywhere text-[15px] leading-[1.35] text-[var(--color-label)]">{displayName}</span>
          <span className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[12px] tabular-nums text-[var(--color-muted)]">
            {isSource ? (
              <span>Source · read only</span>
            ) : (
              <>
                {artifact.revisionNumber ? <span>Revision {artifact.revisionNumber}</span> : null}
                <span>{artifact.updatedAt}</span>
              </>
            )}
          </span>
        </span>
      </Button>
    </div>
  )
}

type SourceFolder = { name: string; folders: Map<string, SourceFolder>; files: CoworkArtifact[] }
const IMPLICIT_SOURCE_ROOTS = new Set(["inputs", "sources"])

function sourceTree(artifacts: CoworkArtifact[]): SourceFolder {
  const root: SourceFolder = { name: "", folders: new Map(), files: [] }
  for (const artifact of artifacts) {
    const parts = (artifact.path || artifact.name).split("/").filter(Boolean)
    if (parts.length > 1 && IMPLICIT_SOURCE_ROOTS.has(parts[0].toLowerCase())) {
      parts.shift()
    }
    const folders = parts.slice(0, -1)
    let node = root
    for (const name of folders) {
      const existing = node.folders.get(name)
      if (existing) {
        node = existing
      } else {
        const created: SourceFolder = { name, folders: new Map(), files: [] }
        node.folders.set(name, created)
        node = created
      }
    }
    node.files.push(artifact)
  }
  return root
}

function SourceFolderRows({ node, depth, onArtifactOpen }: { node: SourceFolder; depth: number; onArtifactOpen?: (artifactId: string, title: string, trigger: HTMLButtonElement) => void }) {
  const folders = [...node.folders.values()].toSorted((left, right) => left.name.localeCompare(right.name))
  const files = node.files.toSorted((left, right) => left.name.localeCompare(right.name))
  return (
    <>
      {folders.map((folder) => (
        <Collapsible key={`${depth}-${folder.name}`} defaultOpen={depth === 0}>
          <CollapsibleTrigger
            aria-label={`${folder.name} folder`}
            className="group flex min-h-8 w-full items-center gap-2 rounded-[var(--radius-control)] px-2 text-left text-[14px] font-medium text-[var(--color-body)] hover:bg-[var(--color-accent-tint)]"
            style={{ paddingLeft: `${8 + depth * 12}px` }}
          >
            <ChevronDownIcon className="size-3.5 shrink-0 transition-transform group-data-[panel-open]:rotate-180 motion-reduce:transition-none" aria-hidden="true" />
            <FolderIcon className="size-3.5 shrink-0 text-[var(--color-muted)]" aria-hidden="true" />
            <span className="truncate">{folder.name}</span>
          </CollapsibleTrigger>
          <CollapsibleContent>
            <SourceFolderRows node={folder} depth={depth + 1} onArtifactOpen={onArtifactOpen} />
          </CollapsibleContent>
        </Collapsible>
      ))}
      {files.map((artifact) => (
        <div key={artifact.artifactId ?? artifact.path ?? artifact.name} style={{ paddingLeft: `${depth * 12}px` }}>
          <ArtifactRow artifact={artifact} onArtifactOpen={onArtifactOpen} />
        </div>
      ))}
    </>
  )
}

function FileSection({
  title,
  artifacts,
  emptyCopy,
  onArtifactOpen,
  folders = false,
}: {
  title: string
  artifacts: CoworkArtifact[]
  emptyCopy: string
  onArtifactOpen?: (artifactId: string, title: string, trigger: HTMLButtonElement) => void
  folders?: boolean
}) {
  return (
    <section className="flex flex-col gap-1.5 px-3 py-4">
      <div className="flex items-center justify-between gap-2 px-2">
        <Eyebrow>{title}</Eyebrow>
        {artifacts.length > 0 ? <span className="text-[12px] tabular-nums text-[var(--color-muted)]">{artifacts.length}</span> : null}
      </div>
      {artifacts.length === 0 ? (
        <p className="px-2 text-[14px] text-[var(--color-muted)]">{emptyCopy}</p>
      ) : folders ? (
        <div className="flex flex-col"><SourceFolderRows node={sourceTree(artifacts)} depth={0} onArtifactOpen={onArtifactOpen} /></div>
      ) : (
        <div className="flex flex-col">
          {artifacts.map((artifact) => (
            <ArtifactRow
              key={artifact.artifactId ?? artifact.name}
              artifact={artifact}
              onArtifactOpen={onArtifactOpen}
            />
          ))}
        </div>
      )}
    </section>
  )
}

export const OUTPUT_STATUSES = new Set(["active", "candidate_owned", "generated_evidence"])
const SOURCE_STATUSES = new Set(["source", "read_only"])

export function RightRail({
  steps,
  artifacts,
  onStepClick,
  onArtifactOpen,
}: {
  steps: CoworkProgressStep[]
  artifacts: CoworkArtifact[]
  onStepClick?: (targetId: string) => void
  onArtifactOpen?: (artifactId: string, title: string, trigger: HTMLButtonElement) => void
}) {
  const outputs = artifacts.filter((artifact) => artifact.status && OUTPUT_STATUSES.has(artifact.status))
  const sources = artifacts.filter((artifact) => artifact.status && SOURCE_STATUSES.has(artifact.status))
  const unclassified = artifacts.filter((artifact) => !artifact.status || (!OUTPUT_STATUSES.has(artifact.status) && !SOURCE_STATUSES.has(artifact.status)))
  return (
    <aside aria-label="Files & activity" className="flex h-full min-w-0 flex-col overflow-y-auto bg-[var(--color-canvas)] ops-scroll-region scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent">
      {steps.length > 0 ? <AssistantProgress steps={steps} onStepClick={onStepClick} /> : null}
      {/* The file list, without the progress block above it: the tour's second
          step spotlights every file the candidate has, not one section. */}
      <div id="cowork-tour-files" className="flex min-w-0 flex-col">
        <FileSection
          title="Outputs"
          artifacts={outputs}
          emptyCopy="No outputs yet"
          onArtifactOpen={onArtifactOpen}
        />
        <FileSection title="Sources" artifacts={sources} emptyCopy="No source files" onArtifactOpen={onArtifactOpen} folders />
        {unclassified.length > 0 ? <FileSection title="Unclassified files" artifacts={unclassified} emptyCopy="" onArtifactOpen={onArtifactOpen} /> : null}
      </div>
    </aside>
  )
}
