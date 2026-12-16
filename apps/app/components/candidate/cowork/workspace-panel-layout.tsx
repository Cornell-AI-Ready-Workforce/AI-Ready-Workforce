"use client"

import type { ReactNode } from "react"

import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable"
import { cn } from "@/lib/utils"

import type { WorkspacePanels } from "./use-workspace-panels"

// Panel sizes with no file open, and while a file is open. A deck opens the
// file pane at half the workspace; the candidate drags the handles for more.
const CLOSED_FILE_PANEL_SIZES = { task: "18%", conversation: "60%", files: "22%" } as const
const OPEN_FILE_PANEL_SIZES = {
  file: { task: "16%", conversation: "33%", files: "13%", activeFile: "38%" },
  deck: { task: "14%", conversation: "23%", files: "13%", activeFile: "50%" },
} as const

// L609: the conversation and the open file float as soft cards on the canvas.
// Panels with this class also carry data-cowork-tour-card: the tour lights a
// card it spotlights on the card's own box and corners.
const CARD_PANEL_CLASS = "min-w-0 rounded-[var(--radius-panel)] bg-[var(--color-surface-card)] shadow-[var(--shadow-soft)]"
const RESIZE_HANDLE_CLASS = "w-2 bg-transparent after:w-2 after:bg-transparent hover:after:bg-[var(--color-border-strong)] focus-visible:ring-2 focus-visible:ring-[var(--color-accent)]"

const TASK_PANE_RESIZE_LABEL = "Resize task and conversation"
const FILE_PANE_RESIZE_LABEL = "Resize conversation and files"
const ACTIVE_FILE_RESIZE_LABEL = "Resize file navigator and active file"

// The workspace's resizable panels: the task brief, the conversation, the
// Files navigator and, while a file is open, the active file. Only whether a
// file is open, and whether it is a deck, decides their sizes.
export function WorkspacePanelLayout({
  panels,
  fileOpen,
  deckOpen,
  filesLocked,
  brief,
  conversation,
  navigator,
  activeFile,
}: {
  panels: WorkspacePanels
  fileOpen: boolean
  deckOpen: boolean
  filesLocked: boolean
  brief: ReactNode
  conversation: ReactNode
  navigator: ReactNode
  activeFile: ReactNode
}) {
  const { panelOpen, setPanelOpen, taskPanelRef, filesPanelRef, activeFilePanelRef } = panels
  const openFileSizes = OPEN_FILE_PANEL_SIZES[deckOpen ? "deck" : "file"]
  const sizes = fileOpen ? openFileSizes : CLOSED_FILE_PANEL_SIZES
  return (
    <div className="min-h-0 flex-1 overflow-x-auto" tabIndex={0} role="region" aria-label="Workspace panels">
    <ResizablePanelGroup orientation="horizontal" className={cn("h-full pr-2 pb-2", fileOpen ? "min-w-[1100px]" : "min-w-[768px]")}>
      <ResizablePanel id="task" panelRef={taskPanelRef} defaultSize={sizes.task} minSize={220} className="min-w-0">
        {brief}
      </ResizablePanel>
      <ResizableHandle
        withHandle
        id="cowork-tour-resize"
        aria-label={TASK_PANE_RESIZE_LABEL}
        title="Double-click to reset widths"
        onDoubleClick={() => taskPanelRef.current?.resize(sizes.task)}
        className={RESIZE_HANDLE_CLASS}
      />
      <ResizablePanel id="conversation" defaultSize={sizes.conversation} minSize={320} className={CARD_PANEL_CLASS} data-cowork-tour-card>
        {conversation}
      </ResizablePanel>
      <ResizableHandle
        withHandle
        aria-label={FILE_PANE_RESIZE_LABEL}
        title="Double-click to reset widths"
        onDoubleClick={() => filesPanelRef.current?.resize(sizes.files)}
        // L609: with Files collapsed this gap would double the 8 px card
        // gap and inset; the 8 px drag area stays over the edge.
        className={cn(RESIZE_HANDLE_CLASS, !panelOpen && "w-0 [&>div]:hidden")}
      />
      <ResizablePanel
        id="files"
        panelRef={filesPanelRef}
        // While the Task 1 tour runs, no separator collapses Files (L751).
        collapsible={!filesLocked}
        collapsedSize="0%"
        defaultSize={sizes.files}
        minSize={192}
        className="min-w-0"
        // Keep panelOpen the single source of truth: a separator drag or
        // keyboard resize below minSize collapses this panel without going
        // through the TopBar toggle, so mirror the collapsed/expanded state
        // back into panelOpen. This keeps the toggle label, the hidden
        // wiring, and the tour mount gate in sync with the real pane size.
        onResize={(size) => setPanelOpen(size.asPercentage > 0)}
      >
        <div hidden={!panelOpen} className="h-full min-h-0 min-w-0">{navigator}</div>
      </ResizablePanel>
      {fileOpen ? (
        <>
          <ResizableHandle
            withHandle
            aria-label={ACTIVE_FILE_RESIZE_LABEL}
            title="Double-click to reset widths"
            onDoubleClick={() => {
              filesPanelRef.current?.resize(openFileSizes.files)
              activeFilePanelRef.current?.resize(openFileSizes.activeFile)
            }}
            className={RESIZE_HANDLE_CLASS}
          />
          {/* The panel library remembers a layout per set of panel ids, so a
              deck's own id gives it its own layout: the first deck opens at
              half the workspace, and a later one where the candidate left it. */}
          <ResizablePanel id={deckOpen ? "active-deck" : "active-file"} panelRef={activeFilePanelRef} defaultSize={openFileSizes.activeFile} minSize={320} className={CARD_PANEL_CLASS} data-cowork-tour-card>
            {activeFile}
          </ResizablePanel>
        </>
      ) : null}
    </ResizablePanelGroup>
    </div>
  )
}
