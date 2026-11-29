// ADR 0026 D103: both arms end their between-task page with one "Begin Task 2"
// press that records whatever is still missing, in order, then launches. A step
// that is already recorded on the server is passed as null and skipped, so a
// reload lets the candidate finish without re-sending what was saved.

export interface BeginTask2Steps<Recorded> {
  /** Records the reflection and returns the server's record, or null on failure. */
  recordReflection: (() => Promise<Recorded | null>) | null
  /** Records the usefulness answer, or null when the server already has it. */
  recordReaction: (() => Promise<boolean>) | null
  /** Launches Task 2 from the record this press just made, when it made one. */
  launch: (recorded: Recorded | null) => Promise<boolean>
}

/** Each step reports its own failure; a failure stops the sequence there. */
export async function beginTask2<Recorded>(steps: BeginTask2Steps<Recorded>): Promise<boolean> {
  let recorded: Recorded | null = null
  if (steps.recordReflection) {
    recorded = await steps.recordReflection()
    if (recorded === null) return false
  }
  if (steps.recordReaction && !(await steps.recordReaction())) return false
  return steps.launch(recorded)
}

// L217: the hand-off states the Task 1 session's time limit. Task 2 runs the
// same family, so it has the same limit. A run with no limit, or a session the
// page could not read, gets the sentence without a time.
export function nextTaskSentence(timeLimitMinutes: number | null): string {
  return timeLimitMinutes === null
    ? "Next: a second task. New scenario."
    : `Next: a second task. New scenario, same ${timeLimitMinutes} minutes. The clock starts when you begin.`
}
