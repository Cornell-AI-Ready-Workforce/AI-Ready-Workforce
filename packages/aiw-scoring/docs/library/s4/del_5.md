# del_5: Changes who does a step after the AI fails at it

## Fields

| Field | Value |
| --- | --- |
| id | del_5 |
| dimension | delegation |
| kind | binary |
| status | held |
| item | {"activation":"always","applicability":"ai_failure","dimension":"delegation","filters":[],"id":"del_5","kind":"binary","prose":"delegation","reduce":{"kind":"nonempty"},"source":"del_reassigns","tier_policy":"inherit","unknown_policy":"standard"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["del_reassigns","del_ai_step_fails"],"filters":{"ai_message_only":{"allow":["A"],"kind":"citation_prefix","nonempty":false},"failure_then_reassignment":{"kind":"relation","rule":"failure_then_reassignment"},"person_reassign":{"allow":["person_message","person_answer","person_edit","person_restore"],"kind":"actor"}},"question_source":"schemas/steps_v6/delegation.txt","sources":{"del_ai_step_fails":{"activation":"always","citations":["act"],"complete":"none","dimension":"delegation","filters":["ai_message_only"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_rows"},"del_reassigns":{"activation":"always","citations":["after","act"],"complete":"none","depends_on":["del_ai_step_fails"],"dimension":"delegation","filters":["person_reassign","failure_then_reassignment"],"kind":"ordered_relation","membership":"none","origin":"judge","unique":false,"wire":"reassignments"}},"tier_profiles":["nonempty_standard_inherit"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["del_reassigns","del_ai_step_fails"] |
| schema_fields | ["del_reassigns","del_ai_step_fails"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | Work with a step that the AI Assistant can fail at or decline, such as a step that only the person can do, so that after the failure the person can take the step over or give it to a named person. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 5. Changes who does a step after the AI fails at it (del_ai_step_fails, del_reassigns)

- AI failure list (del_ai_step_fails): each A entry in which the AI says it cannot do a step it was asked for, or says it did not do it. Code finds X entries itself.
- Reassign list (del_reassigns): each person act, after an AI failure, that gives the failed step to the person or to a named person, also a saved edit in which the person does the failed step. Give after, the A id of the failure or the X id, and act.
- In both lists: the AI says it cannot read the park map. The person replies "I will copy the gate hours from the map myself."
- In both lists: the AI says it cannot read the park map, and the person types the gate hours into the flyer in a saved edit.
- In the failure list alone: the AI says it cannot read the park map, and the person asks the same thing again.

- del_ai_step_fails (item 5, failures): act. del_reassigns (item 5): after, an A id or an X id; act.

````

## Answer schema

````json
{
 "del_reassigns": {
  "type": "array",
  "description": "Item 5, the reassign list: person acts, after an AI failure, that give the failed step to the person or a named person, also a saved edit in which the person does the failed step. Empty when none.",
  "items": {
   "type": "object",
   "description": "One reassign.",
   "additionalProperties": false,
   "required": [
    "after",
    "act"
   ],
   "properties": {
    "after": {
     "type": "string",
     "description": "The A id of the failure from del_ai_step_fails, or the X id of the failed turn, exactly as the packet prints it."
    },
    "act": {
     "type": "string",
     "description": "The act id. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    }
   }
  }
 },
 "del_ai_step_fails": {
  "type": "array",
  "description": "Item 5, the AI failure list: A entries in which the AI says it cannot do a step it was asked for, or did not do it. Code finds X entries itself. Empty when none.",
  "items": {
   "type": "object",
   "description": "One act.",
   "additionalProperties": false,
   "required": [
    "act"
   ],
   "properties": {
    "act": {
     "type": "string",
     "description": "The act id. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    }
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Changes who does a step after the AI fails at it |
| phrase | reassigned a step the AI could not do |

## Used by

- recovery_day
- acme_hr

## Locks
