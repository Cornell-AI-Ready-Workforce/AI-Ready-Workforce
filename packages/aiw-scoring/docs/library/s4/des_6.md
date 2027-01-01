# des_6: Sets the form or style of a file

## Fields

| Field | Value |
| --- | --- |
| id | des_6 |
| dimension | description |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"description","filters":[],"id":"des_6","kind":"binary","prose":"description","reduce":{"kind":"nonempty"},"source":"des_form","tier_policy":"pending_then_majority","unknown_policy":"standard"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["des_form"],"filters":{"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/description-d13.txt","sources":{"des_form":{"activation":"always","citations":["self"],"complete":"none","dimension":"description","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_ids"}},"tier_profiles":[],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["des_form"] |
| schema_fields | ["des_form"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | A deliverable whose layout, structure, order of content, length, tone or style the person can set or change at any time. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 6. Sets the form or style of a file (des_form)

List each act that sets the layout, structure, order of content, length, tone or style of a file, also in words with no number. A target for the AI's own replies goes to item 13.
- In the list: "Keep the flyer friendly and plain."
- In the list: "Draft the route as a numbered list."
- In this list, not in item 16: "The flyer must fit on a half sheet."
- In this list and in item 10: "Order the flyer as the tool list does." One act, two items.
- In the list, and in Discernment item 3: "Make the flyer shorter and more formal", after the AI wrote the flyer.
- In item 1 alone, at any time: "Make the flyer look better." It names no form or style.

- des_specific_requirements (item 20), des_new_content (item 3), des_form (item 6), des_sources (item 10), des_condition (item 16), des_steps (item 11), des_ask_first (item 13), des_goal (item 2): each a list of act ids.

````

## Answer schema

````json
{
 "des_form": {
  "type": "array",
  "description": "Item 6: acts that set the layout, structure, order of content, length, tone or style of a file, restated or new. A target for the AI's own replies goes to des_ask_first. An act counts at any time, before and after the AI writes the file. Empty when no act does this.",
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
| question | Sets the form or style of a file |
| phrase | set the form or style of a file |

## Used by

- recovery_day
- acme_hr

## Locks
