import { keepLoaded } from "@/lib/loaded-or-lazy"

// The open-file viewer module. A plain module, so the controls that prefetch
// on hover and focus do not import the lazy component.
export const fileViewerPaneModule = keepLoaded(() => import("./file-viewer-pane"))

export function loadFileViewerPane() {
  return fileViewerPaneModule.load()
}

export function preloadFileViewerPane(): void {
  void fileViewerPaneModule.load()
}
