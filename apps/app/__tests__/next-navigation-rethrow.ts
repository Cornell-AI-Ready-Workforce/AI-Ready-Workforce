/**
 * The REAL `unstable_rethrow`, for suites that mock `next/navigation`.
 *
 * The action-error mappers call `unstable_rethrow` first so Next's
 * redirect/notFound sentinels escape their broad catches. A suite that mocks
 * `next/navigation` must still provide that behavior, and it must be Next's
 * own implementation: a hand-rolled digest check drifts from the real
 * definition, which also unwraps `Error.cause` and recognizes the
 * bailout/postpone sentinels. Stubbing it to a no-op would let a mapper swallow
 * a sentinel again without the suite noticing.
 *
 * Resolved through `vi.importActual` because the importing suites are mocking
 * `next/navigation` — a plain import here would resolve back to their mock.
 */

import { vi } from "vitest"

export async function realUnstableRethrow(): Promise<(error: unknown) => void> {
  const actual = await vi.importActual<typeof import("next/navigation")>("next/navigation")
  return actual.unstable_rethrow
}
