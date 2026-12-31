# des_13: Sets how the AI works with the person

## Fields

| Field | Value |
| --- | --- |
| id | des_13 |
| dimension | description |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"description","filters":[],"id":"des_13","kind":"binary","prose":"description","reduce":{"kind":"nonempty"},"source":"des_ask_first","tier_policy":"pending_then_majority","unknown_policy":"standard"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["des_ask_first"],"filters":{"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/description-d13.txt","sources":{"des_ask_first":{"activation":"always","citations":["self"],"complete":"none","dimension":"description","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_ids"}},"tier_profiles":[],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["des_ask_first"] |
| schema_fields | ["des_ask_first"] |
| trigger | null |
| tier | {"guess":false,"tier":"hard"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | Work with choices or unsettled points that the AI could settle alone, so that the person can tell the AI to ask first, list its assumptions, flag doubt, push back or keep a reply style. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 13. Sets how the AI works with the person (des_ask_first)

List each act that tells the AI to ask first, list its assumptions, flag doubt or push back, or sets the style of its replies: short or detailed, challenging or supportive.
- In the list: "Ask me before you pick the route." "Tell me where you are guessing." "Keep your answers short." "Challenge my plan if it has holes."
- In the list, before the AI wrote the sign-up form: "You keep listing every option; give me one recommendation."
- In the list, also after the AI wrote both files: "Before you change anything else, tell me where you are guessing."
- In item 1 alone: "The flyer reads well. Keep your answers short", after the AI wrote the flyer, not the form. The message names only the flyer.

- des_specific_requirements (item 20), des_new_content (item 3), des_form (item 6), des_sources (item 10), des_condition (item 16), des_steps (item 11), des_ask_first (item 13), des_goal (item 2): each a list of act ids.

````

## Answer schema

````json
{
 "des_ask_first": {
  "type": "array",
  "description": "Item 13: acts that tell the AI to ask first, list its assumptions, flag doubt or push back, or set the style of its replies, also when the act judges the AI's earlier turns. An act that tells the AI to ask first, list its assumptions, flag doubt or push back counts at any time. An act on the style of the AI's replies counts when at least one of its message files is work the AI has not written; otherwise it goes in des_writes alone. Empty when no act does this.",
  "items": {
   "type": "string",
   "description": "An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Sets how the AI works with the person |
| phrase | told the AI how to work with you |

## Used by

- recovery_day
- acme_hr

## Locks
