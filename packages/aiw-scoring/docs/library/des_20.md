# des_20: Names a specific requirement a file must hold

## Fields

| Field | Value |
| --- | --- |
| id | des_20 |
| dimension | description |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"description","filters":["before_file"],"id":"des_20","kind":"binary","prose":"description","reduce":{"kind":"nonempty"},"source":"des_specific_requirements","tier_policy":"pending_then_majority","unknown_policy":"standard"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["des_specific_requirements"],"filters":{"before_file":{"aggregation":"any_target","before_submission":false,"boundary":"first_ai_revision_per_file","fallback":"all_known_files","kind":"timing","side":"before"},"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/description-d13.txt","sources":{"des_specific_requirements":{"activation":"always","citations":["self"],"complete":"none","dimension":"description","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_ids"}},"tier_profiles":["nonempty_standard_pending_then_majority"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["des_specific_requirements"] |
| schema_fields | ["des_specific_requirements"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | A deliverable that must state or hold named values, facts, sections or details, so that the person can name one that the file must hold. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 20. Names a specific requirement a file must hold (des_specific_requirements)

List each act that names a value, a fact, a section, an item or a detail that a file must state or hold.
- A form or style target goes to item 6 alone. A rule, a match or a leave-out goes to item 16 alone.
- In the list: "Say on the flyer that the cleanup ends at 1:40", also when the brief gives that time.
- In the list: "The sign-up form needs a line for each volunteer's shirt size."
- In item 1 alone: "Put everything the brief asks for on the flyer." It names no requirement.
- In Delegation item 6, not here: "Use the north gate as the meeting point." The meeting point is an open choice.
- In Discernment item 12, not here: the same end time, after the AI wrote the flyer.

- des_specific_requirements (item 20), des_new_content (item 3), des_form (item 6), des_sources (item 10), des_condition (item 16), des_steps (item 11), des_ask_first (item 13), des_goal (item 2): each a list of act ids.

````

## Answer schema

````json
{
 "des_specific_requirements": {
  "type": "array",
  "description": "Item 20: acts that name a value, a fact, a section, an item or a detail that a file must state or hold, restated from the brief or new. A form or style target goes to des_form alone; a rule, a match or a leave-out goes to des_condition alone. A value that decides an open choice goes to Delegation. File timing applies: list an act when at least one of its message files is work the AI has not written; otherwise it goes to Discernment. Empty when no act does this.",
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
| question | Names a specific requirement a file must hold |
| phrase | named a detail a file had to hold |

## Used by

- recovery_day
- acme_hr

## Locks
