# des_3: Adds content or a value the brief does not give

## Fields

| Field | Value |
| --- | --- |
| id | des_3 |
| dimension | description |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"description","filters":["before_file"],"id":"des_3","kind":"binary","prose":"description","reduce":{"kind":"nonempty"},"source":"des_new_content","tier_policy":"pending_then_majority","unknown_policy":"standard"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["des_new_content"],"filters":{"before_file":{"aggregation":"any_target","before_submission":false,"boundary":"first_ai_revision_per_file","fallback":"all_known_files","kind":"timing","side":"before"},"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/description-d13.txt","sources":{"des_new_content":{"activation":"always","citations":["self"],"complete":"none","dimension":"description","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_ids"}},"tier_profiles":["nonempty_standard_pending_then_majority"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["des_new_content"] |
| schema_fields | ["des_new_content"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | A deliverable with room for content or a value that the brief, the request email and the starting files do not name, such as a detail from a source or from the person's own judgment. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"}] |

## Judge text

````text
### Item 3. Adds content or a value the brief does not give (des_new_content)

List each act of item 20 whose content or value is not content the brief gives (Terms). It counts also when the person takes it from a source and the brief does not ask for it.
- In this list and in item 20: "Add a short note on gloves to the flyer", when the brief does not ask for gloves.
- In this list and in item 20: "Add a water break at 10:30", when the brief gives no break.

- des_specific_requirements (item 20), des_new_content (item 3), des_form (item 6), des_sources (item 10), des_condition (item 16), des_steps (item 11), des_ask_first (item 13), des_goal (item 2): each a list of act ids.

````

## Answer schema

````json
{
 "des_new_content": {
  "type": "array",
  "description": "Item 3: the acts of des_specific_requirements whose content or value neither the brief nor the request email gives. File timing applies: list an act when at least one of its message files is work the AI has not written; otherwise it goes to Discernment. Empty when no act does this.",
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
| question | Adds content or a value the brief does not give |
| phrase | asked for content the brief did not give |

## Used by

- recovery_day

## Locks
