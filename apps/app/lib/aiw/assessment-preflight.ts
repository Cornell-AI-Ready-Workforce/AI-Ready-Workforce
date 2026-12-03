import "server-only"

import type { AiwApiClient } from "@/lib/aiw/client"

export async function acknowledgeAssessmentPreflight(
  client: Pick<AiwApiClient, "ingestEvents">,
  session: { id: string; policy: { preflight_acknowledged?: boolean; assessment_type?: string } },
  accessToken: string,
): Promise<void> {
  if (session.policy.preflight_acknowledged === true) return
  const assessmentType = typeof session.policy.assessment_type === "string" ? session.policy.assessment_type : null
  await client.ingestEvents(accessToken, session.id, [
    {
      event_type: "candidate_preflight_acknowledged",
      payload: {
        acknowledged_items: ["task_expectations", "ai_policy", "feedback_visibility"],
        surface: "cowork_workspace",
        ...(assessmentType ? { assessment_type: assessmentType } : {}),
      },
    },
    { event_type: "preflight_completed", payload: { source: "entry_launch" } },
  ])
}
