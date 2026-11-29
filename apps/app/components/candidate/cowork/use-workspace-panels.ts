"use client"

import { useRef, useState } from "react"
import { usePanelRef } from "react-resizable-panels"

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
  }
}

export type WorkspacePanels = ReturnType<typeof useWorkspacePanels>
