"use client"

import { useRef } from "react"
import { useRouter } from "next/navigation"

// Issue #433: a poll tick first sends a conditional GET for `path` (a candidate
// BFF read) with the last ETag that read returned. A 304 skips the page refresh.
// A 200 means the data changed, so the page refreshes. Any other result (a
// network error, 5xx, 409) also refreshes, so the page's own handling runs.
// A null `path` refreshes without the read. A read whose `signal` aborted
// (polling stopped, for example on a final result) refreshes nothing.
export function useConditionalRefresh(path: string | null): (signal?: AbortSignal) => Promise<void> {
  const router = useRouter()
  const validatorRef = useRef<{ path: string; etag: string } | null>(null)

  return async (signal) => {
    if (path === null) {
      router.refresh()
      return
    }
    const validator = validatorRef.current
    let response: Response
    try {
      response = await fetch(path, {
        cache: "no-store",
        headers: validator?.path === path ? { "If-None-Match": validator.etag } : {},
        signal,
      })
    } catch {
      if (!signal?.aborted) router.refresh()
      return
    }
    if (signal?.aborted || response.status === 304) return
    const etag = response.headers.get("ETag")
    if (response.status === 200 && etag) validatorRef.current = { path, etag }
    router.refresh()
  }
}
