"use client"

import { lazy, useState, type ComponentProps } from "react"

import type { FileViewerPane as LoadedFileViewerPane } from "./file-viewer-pane"
import { loadedFileViewerPane, loadFileViewerPane } from "./load-file-viewer-pane"

// The open-file viewer (format views, editors, revision history) mounts only
// when a file opens, so it stays out of the workspace's first-load JS. Each
// control that opens a file starts the download on hover and focus.

// React.lazy, not next/dynamic: the viewer's imperative handle rides on `ref`,
// and React.lazy passes `ref` through in every build. The caller holds the
// Suspense boundary, so the file-open measurement ends on the loaded viewer.
const LazyFileViewerPane = lazy(async () => ({ default: (await loadFileViewerPane()).FileViewerPane }))

export function FileViewerPane(props: ComponentProps<typeof LoadedFileViewerPane>) {
  // Loaded code renders directly. React.lazy suspends on its first render even
  // when the module is already loaded, and a click then holds the fallback
  // for React's 300 ms reveal throttle. Each open keeps the component it
  // mounted with, so a download that ends mid-open does not remount the viewer.
  const [Viewer] = useState(() => loadedFileViewerPane()?.FileViewerPane ?? LazyFileViewerPane)
  return <Viewer {...props} />
}
