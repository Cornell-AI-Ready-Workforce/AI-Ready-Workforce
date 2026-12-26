import type { RefObject } from "react"

import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

import type { AddWorkspaceContext, ContextSelectionSource } from "@/components/candidate/cowork/context-selection"
import type { FileDraftSaves } from "@/components/candidate/cowork/file-draft-saves"
import type { FileDraft } from "@/components/candidate/cowork/use-file-draft"

/** What every format's Work view (the document, History closed) receives from the file pane. */
export type FormatWorkProps = {
  artifact: CandidateWorkspaceArtifact
  title: string
  draft: FileDraft
  saves: FileDraftSaves
  // The latest revision's Add to chat identity, by the format's anchor.
  contextSource: ContextSelectionSource | null
  // The Markdown Source or Edit switch is on.
  markdownSource: boolean
  tourDemo: boolean
  textEditorRef: RefObject<HTMLTextAreaElement | null>
  onReadLatestArtifact?: () => Promise<CandidateWorkspaceArtifact>
  onAddContext?: AddWorkspaceContext
  // The candidate's Cancel has discarded the draft.
  onDraftCancel?: () => void
}
