import { useMountEffect } from "@/hooks/use-mount-effect"

const MAX_TIMEOUT_MS = 2_147_000_000

/** End a keyed operator session when its backend-issued expiry time arrives. */
export function useOperatorSessionExpiry(expiresAt: string, onExpired: () => void): void {
  useMountEffect(() => {
    let timeoutId: number | undefined

    function schedule(): void {
      const remaining = Date.parse(expiresAt) - Date.now()
      if (remaining <= 0) {
        onExpired()
        return
      }
      timeoutId = window.setTimeout(schedule, Math.min(remaining, MAX_TIMEOUT_MS))
    }

    schedule()
    return () => {
      if (timeoutId !== undefined) {
        window.clearTimeout(timeoutId)
      }
    }
  })
}
