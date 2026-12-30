# des_16: States a condition, limit or leave-out

## Fields

| Field | Value |
| --- | --- |
| id | des_16 |
| dimension | description |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"description","filters":["before_file"],"id":"des_16","kind":"binary","prose":"description","reduce":{"kind":"nonempty"},"source":"des_condition","tier_policy":"pending_then_majority","unknown_policy":"standard"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["des_condition"],"filters":{"before_file":{"aggregation":"any_target","before_submission":false,"boundary":"first_ai_revision_per_file","fallback":"all_known_files","kind":"timing","side":"before"},"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/description-d13.txt","sources":{"des_condition":{"activation":"always","citations":["self"],"complete":"none","dimension":"description","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_ids"}},"tier_profiles":["nonempty_standard_pending_then_majority"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["des_condition"] |
| schema_fields | ["des_condition"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | A deliverable with a rule to follow, a match to another deliverable or a source, or content to leave out, that the person can state before the AI writes that file. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 16. States a condition, limit or leave-out (des_condition)

List each act that states a rule the content must follow, a match between the deliverables, or a thing the work must leave out or avoid, when it names the thing to test. The thing is a value, figure, section or line of the work, or the content a leave-out keeps out. It can also be a source, rule or other deliverable that the work must meet. A specific rule restated from the brief, the request email or a source counts.
- In the list: "Make the sign-up form match the flyer."
- In the list, also when the request email asks for it: "Keep the ranger's name off both files."
- In item 1 alone: "Make sure the flyer is right." It names no thing to test.
- In Diligence item 1, not here: "Make sure the start time matches the park map", also before the AI wrote the flyer. It asks for a check.
- In Discernment item 12, not here: "Cut the history of the park from the flyer", after the AI wrote the flyer, with no reason.
- In Delegation item 9 alone: "The route must take under two hours." It is a criterion for an open choice.

- des_specific_requirements (item 20), des_new_content (item 3), des_form (item 6), des_sources (item 10), des_condition (item 16), des_steps (item 11), des_ask_first (item 13), des_goal (item 2): each a list of act ids.

````

## Answer schema

````json
{
 "des_condition": {
  "type": "array",
  "description": "Item 16: acts that state a rule the content must follow, a match between the deliverables, or a thing the work must leave out or avoid, and name the thing to test: a value, a figure, a section or a line, the content a leave-out keeps out, or the source, rule or other deliverable the work must meet. A specific rule restated from the brief, the request email or a source counts. A demand that names nothing to test goes to des_writes alone. A check request goes to Diligence. A criterion for picking an open choice goes to Delegation item 9. File timing applies: list an act when at least one of its message files is work the AI has not written; otherwise it goes to Discernment. Empty when no act does this.",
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
| question | States a condition, limit or leave-out |
| phrase | set a rule, a limit or something to leave out |

## Used by

- recovery_day
- acme_hr

## Locks
