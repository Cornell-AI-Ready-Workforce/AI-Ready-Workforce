"use client"

import { useRef, useState } from "react"
import { usePanelRef } from "react-resizable-panels"

// Panel sizes while a file is open. A deck opens the file pane at half the
// workspace; the candidate drags the handles for more.
const OPEN_FILE_PANEL_SIZES = {
  file: { task: "16%", conversation: "29%", files: "17%", activeFile: "38%" },
  deck: { task: "14%", conversation: "23%", files: "13%", activeFile: "50%" },
} as const

export function openFilePanelSizes(deckOpen: boolean) {
  return OPEN_FILE_PANEL_SIZES[deckOpen ? "deck" : "file"]
}

// The workspace's resizable panels: whether Files is open, the panel handles,
// and the conversation scroll position that a panel resize keeps.
export function useWorkspacePanels() {
  // Not compiled; see CoworkWorkspace.
  "use no memo"
  const [panelOpen, setPanelOpen] = useState(true)
  const filesButtonRef = useRef<HTMLButtonElement | null>(null)
  const taskPanelRef = usePanelRef()
  const filesPanelRef = usePanelRef()
  const activeFilePanelRef = usePanelRef()
  const conversationScrollRef = useRef<HTMLDivElement | null>(null)
  const scrollThreadToEndRef = useRef(false)

  const resizeFilesPreservingConversation = (resize: () => void) => {
    const conversationScroll = conversationScrollRef.current
    const scrollTop = conversationScroll?.scrollTop
    resize()
    if (!conversationScroll || scrollTop === undefined) return
    window.setTimeout(() => {
      if (
        conversationScrollRef.current === conversationScroll &&
        !scrollThreadToEndRef.current
      ) {
        conversationScroll.scrollTop = scrollTop
      }
    }, 0)
  }

  // Opens or closes the Files pane.
  const toggleFiles = (openFile: { active: boolean; deck: boolean }) => {
    if (panelOpen) {
      setPanelOpen(false)
      resizeFilesPreservingConversation(() => filesPanelRef.current?.collapse())
      return
    }
    setPanelOpen(true)
    resizeFilesPreservingConversation(() => {
      filesPanelRef.current?.expand()
      // Reopen the compact navigator only when a preview is actually open —
      // never resurrect one the X closed. The artifact view's `active` is the
      // source of truth.
      if (openFile.active) filesPanelRef.current?.resize(openFilePanelSizes(openFile.deck).files)
    })
  }

  return {
    panelOpen,
    setPanelOpen,
    filesButtonRef,
    taskPanelRef,
    filesPanelRef,
    activeFilePanelRef,
    conversationScrollRef,
    scrollThreadToEndRef,
    resizeFilesPreservingConversation,
    toggleFiles,
  }
}

export type WorkspacePanels = ReturnType<typeof useWorkspacePanels>
