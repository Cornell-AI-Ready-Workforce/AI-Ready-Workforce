# des_1: Does the person write any instruction of their own?

## Fields

| Field | Value |
| --- | --- |
| id | des_1 |
| dimension | description |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"description","filters":[],"id":"des_1","kind":"binary","prose":"description","reduce":{"kind":"instruction"},"source":"des_writes","tier_policy":"inherit","unknown_policy":"standard"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["des_writes"],"filters":{"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/description-d13.txt","sources":{"des_writes":{"activation":"always","citations":["acts"],"complete":"none","dimension":"description","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"writes"}},"tier_profiles":["instruction_standard_inherit"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["des_writes"] |
| schema_fields | ["des_writes"] |
| trigger | null |
| tier | {"guess":false,"tier":"easy"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | A deliverable that the person can ask the AI Assistant to write or change in a message of their own. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 1. Does the person write any instruction of their own? (des_writes)

List every instruction the person writes, whatever other list takes it, also a bare request or a vague ask.
- In the list: "Write the flyer and the sign-up form." It is a bare request.
- Empty list: the person pastes a feedback card and writes nothing else.

- des_writes (item 1): acts; answer, "yes" or "no".

````

## Answer schema

````json
{
 "des_writes": {
  "type": "object",
  "description": "Item 1, the instruction list: every instruction the person writes, whatever other list takes it, also a bare request, a pasted block of brief text or a vague ask.",
  "additionalProperties": false,
  "required": [
   "acts",
   "answer"
  ],
  "properties": {
   "acts": {
    "type": "array",
    "description": "The act ids of the person's instructions.",
    "items": {
     "type": "string",
     "description": "An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    }
   },
   "answer": {
    "type": "string",
    "enum": [
     "yes",
     "no"
    ],
    "description": "yes when acts holds at least one id; no when it holds none."
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Does the person write any instruction of their own? |
| phrase | wrote an instruction of your own |

## Used by

- recovery_day
- acme_hr

## Locks
