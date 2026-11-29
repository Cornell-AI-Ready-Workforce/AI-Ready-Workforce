# des_11: Sets the steps or the order of the work

## Fields

| Field | Value |
| --- | --- |
| id | des_11 |
| dimension | description |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"description","filters":["before_file"],"id":"des_11","kind":"binary","prose":"description","reduce":{"kind":"nonempty"},"source":"des_steps","tier_policy":"pending_then_majority","unknown_policy":"standard"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["des_steps"],"filters":{"before_file":{"aggregation":"any_target","before_submission":false,"boundary":"first_ai_revision_per_file","fallback":"all_known_files","kind":"timing","side":"before"},"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/description-d13.txt","sources":{"des_steps":{"activation":"always","citations":["self"],"complete":"none","dimension":"description","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_ids"}},"tier_profiles":["nonempty_standard_pending_then_majority"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["des_steps"] |
| schema_fields | ["des_steps"] |
| trigger | null |
| tier | {"guess":false,"tier":"hard"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | Work with more than one part or step, such as two deliverables or a deliverable with several sections, so that the person can set the steps or their order. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"}] |

## Judge text

````text
### Item 11. Sets the steps or the order of the work (des_steps)

List each act that sets the steps of the work or the order of its parts.
- In the list: "First list the open choices, then draft the flyer."
- In the list: "Start with the flyer; we can do the sign-up form later."

- des_specific_requirements (item 20), des_new_content (item 3), des_form (item 6), des_sources (item 10), des_condition (item 16), des_steps (item 11), des_ask_first (item 13), des_goal (item 2): each a list of act ids.

````

## Answer schema

````json
{
 "des_steps": {
  "type": "array",
  "description": "Item 11: acts that set the steps of the work or the order of its parts, also one part now and another later. A request for the AI's plan goes to des_writes alone. File timing applies: list an act when at least one of its message files is work the AI has not written; otherwise it goes to Discernment. Empty when no act does this.",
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
| question | Sets the steps or the order of the work |
| phrase | set the steps or the order of the work |

## Used by

- recovery_day

## Locks
