"use client"

import { useRef } from "react"

import type { CandidateWorkspaceArtifactRevisionCreateResponse } from "@/lib/aiw/types"

import type { SaveInput } from "./use-file-draft"

type FileViewerMode = "preview" | "source" | "history"

// A save's error and its Retry Save are in the editor, so a failed save leaves
// History, also one that opened while the save ran. The ref holds the view on
// screen, for a save that ends in a later render; null after the pane is gone.
export function useFailedSaveView({ onSave, setMode, onModeChange }: {
  onSave?: (input: SaveInput) => Promise<CandidateWorkspaceArtifactRevisionCreateResponse>
  setMode: (mode: FileViewerMode) => void
  onModeChange?: (mode: FileViewerMode) => void
}) {
  const shownModeRef = useRef<FileViewerMode | null>(null)

  const leaveHistory = () => {
    if (shownModeRef.current !== "history") return
    setMode("preview")
    onModeChange?.("preview")
  }

  // Every save of the text, deck and output editors is sent here.
  const sendSave = onSave && (async (input: SaveInput) => {
    try {
      return await onSave(input)
    } catch (caught) {
      leaveHistory()
      throw caught
    }
  })

  // For a save that can start while History is open: the editor can refuse the
  // draft before it sends anything. Answers whether it saved.
  const showFailedSave = async (save: Promise<unknown>): Promise<boolean> => {
    const saved = Boolean(await save)
    if (!saved) leaveHistory()
    return saved
  }

  const noteShownMode = (mode: FileViewerMode | null) => {
    shownModeRef.current = mode
  }

  return { sendSave, showFailedSave, noteShownMode }
}
