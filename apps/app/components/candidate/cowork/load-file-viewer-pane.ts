type FileViewerModule = typeof import("./file-viewer-pane")

let loaded: FileViewerModule | null = null

// Starts the open-file viewer download. A plain module, so the controls that
// prefetch on hover and focus do not import the lazy component.
export async function loadFileViewerPane(): Promise<FileViewerModule> {
  loaded = await import("./file-viewer-pane")
  return loaded
}

/** The viewer module once a download has finished, else null. */
export function loadedFileViewerPane(): FileViewerModule | null {
  return loaded
}

export function preloadFileViewerPane(): void {
  void loadFileViewerPane()
}
