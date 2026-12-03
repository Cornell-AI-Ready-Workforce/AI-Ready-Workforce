"use client"

import { loadedOrLazy } from "@/lib/loaded-or-lazy"

import { fileViewerPaneModule } from "./load-file-viewer-pane"

// The open-file viewer (format views, editors, revision history) mounts only
// when a file opens, so it stays out of the workspace's first-load JS. Each
// control that opens a file starts the download on hover and focus. The
// viewer's imperative handle rides on `ref`. The caller holds the Suspense
// boundary, so the file-open measurement ends on the loaded viewer.
export const FileViewerPane = loadedOrLazy(fileViewerPaneModule, (loaded) => loaded.FileViewerPane)
