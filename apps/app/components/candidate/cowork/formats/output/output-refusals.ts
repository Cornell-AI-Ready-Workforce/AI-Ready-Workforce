// A refused output save names its rule; the candidate reads one sentence per
// rule, never the code (L198). The sentences live in the shared rule table
// (apps/api/app/resources/output_html_rules.json), which the server's
// output_refusal_message (apps/api/app/content/formats/refusals.py) also reads,
// and DESIGN.md § Files, editing, and selection lists them. Only rules a candidate
// can trigger (typing, pasting, a toolbar action, a save beside a parallel
// revision, a scoped Assistant request) have their own; every other rule
// shows the fallback.

import { RULE_TABLE } from "@/lib/aiw/output-html/rule-table"

export const OUTPUT_REFUSAL_FALLBACK: string = RULE_TABLE.refusals.generic

export const OUTPUT_REFUSAL_MESSAGES: Readonly<Record<string, string>> = RULE_TABLE.refusals.messages

export function outputRefusalMessage(rule: string): string {
  return OUTPUT_REFUSAL_MESSAGES[rule] ?? OUTPUT_REFUSAL_FALLBACK
}
