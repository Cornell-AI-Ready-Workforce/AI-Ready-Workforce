# dil_2: Asks for a general check after the work exists

## Fields

| Field | Value |
| --- | --- |
| id | dil_2 |
| dimension | diligence |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"diligence","filters":["after_file"],"id":"dil_2","kind":"binary","prose":"diligence","reduce":{"kind":"nonempty"},"source":"dil_general_checks","tier_policy":"inherit","unknown_policy":"failed_turn"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["dil_general_checks"],"filters":{"after_file":{"aggregation":"any_target","before_submission":false,"boundary":"first_ai_revision_per_file","fallback":"all_known_files","kind":"timing","side":"after"},"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/diligence.txt","sources":{"dil_general_checks":{"activation":"always","citations":["act"],"complete":"none","dimension":"diligence","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_rows"}},"tier_profiles":["nonempty_failed_turn_inherit_always"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"first_failed_turn_if_not_passed","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["dil_general_checks"] |
| schema_fields | ["dil_general_checks"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | A deliverable that the AI Assistant writes, so that the person can ask for a general check of it for errors after it exists. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 2. Asks for a general check after the work exists (dil_general_checks)

List each act on work that exists (Terms) that asks for a check of the work for errors and names no part, with or without a basis. A whole deliverable is no part. Give act, and basis as in item 1.
- In the list, basis none: "Check the flyer for errors."
- In the list, basis the park map id: "Check the flyer against the park map."
- In the list, basis none, after the AI wrote the flyer and before it wrote the form: "Check your work." It names no file, so both files are its message files.

- dil_general_checks (item 2): act; basis.

````

## Answer schema

````json
{
 "dil_general_checks": {
  "type": "array",
  "description": "Item 2: acts that ask for a check of the work for errors and name no part, with or without a basis, when at least one message file of the act is work that exists (Terms). A whole deliverable is no part. Empty when none.",
  "items": {
   "type": "object",
   "description": "One general check.",
   "additionalProperties": false,
   "required": [
    "act",
    "basis"
   ],
   "properties": {
    "act": {
     "type": "string",
     "description": "The act id. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    },
    "basis": {
     "type": "string",
     "description": "What the check is against, one of: the F id of the open event when it is a file the person has open at that moment; otherwise the sources id of the source the act names, or the word inputs, brief, request_email, other_deliverable or none (the act names no basis)."
    }
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Asks for a general check after the work exists |
| phrase | asked for a check of a draft for errors |

## Used by

- recovery_day
- acme_hr

## Locks
