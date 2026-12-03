// Starts the open-file viewer download. A plain module, so the controls that
// prefetch on hover and focus do not import the lazy component.
export function loadFileViewerPane() {
  return import("./file-viewer-pane")
}

export function preloadFileViewerPane(): void {
  void loadFileViewerPane()
}
