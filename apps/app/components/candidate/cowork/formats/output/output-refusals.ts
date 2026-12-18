// The editor uses the shared rule sentences in output_html_rules.json.
// DESIGN.md lists the messages. The Assistant has a separate generic message.

import { RULE_TABLE } from "@/lib/aiw/output-html/rule-table"

export const OUTPUT_REFUSAL_FALLBACK: string = RULE_TABLE.refusals.generic

export const OUTPUT_REFUSAL_MESSAGES: Readonly<Record<string, string>> = RULE_TABLE.refusals.messages

export function outputRefusalMessage(rule: string): string {
  return OUTPUT_REFUSAL_MESSAGES[rule] ?? OUTPUT_REFUSAL_FALLBACK
}
