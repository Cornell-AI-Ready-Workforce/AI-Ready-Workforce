"use client"

import { lazy } from "react"

import { loadFileViewerPane } from "./load-file-viewer-pane"

// The open-file viewer (format views, editors, revision history) mounts only
// when a file opens, so it stays out of the workspace's first-load JS. Each
// control that opens a file starts the download on hover and focus.
export function OpeningFileStatus() {
  return <p role="status" className="p-4 text-[15px] text-[var(--color-body)]">Opening file…</p>
}

// React.lazy, not next/dynamic: the viewer's imperative handle rides on `ref`,
// and React.lazy passes `ref` through in every build. The caller holds the
// Suspense boundary, so the file-open measurement ends on the loaded viewer.
export const FileViewerPane = lazy(async () => ({ default: (await loadFileViewerPane()).FileViewerPane }))
