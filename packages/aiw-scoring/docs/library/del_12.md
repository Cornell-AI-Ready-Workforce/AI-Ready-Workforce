# del_12: Hands an open choice to the AI with no basis

## Fields

| Field | Value |
| --- | --- |
| id | del_12 |
| dimension | delegation |
| kind | gate |
| status | core |
| item | {"applicability":"open_choices","dimension":"delegation","effect":{"kind":"information"},"id":"del_12","predicate":"nonempty","prose":"delegation","source":"del_no_basis_handoffs","unknown_policy":"fault"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["del_no_basis_handoffs"],"filters":{"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":null,"sources":{"del_no_basis_handoffs":{"activation":"always","citations":["act"],"complete":"none","dimension":"delegation","filters":["person"],"kind":"fact_rows","membership":"open_choices","origin":"judge","unique":false,"wire":"faults"}},"tier_profiles":[],"unknown":{"absent_marker":"fault_exception","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["del_no_basis_handoffs"] |
| schema_fields | ["del_no_basis_handoffs"] |
| trigger | null |
| tier | null |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | Gate, not rated and kept in every unit: it reads the open choices on the facts sheet, so it can record a handoff with no basis only when the scenario has an open choice. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Fault: item 12. Hands an open choice to the AI with no basis (del_no_basis_handoffs)

Give one entry per open choice that a message names and leaves to the AI without saying what the choice should rest on: act, and id, the open-choice id. A message that names two such choices gives two entries.
- In the list: "You choose the meeting point."
- In no list: the person says nothing about the route, and the AI picks one. It is silence, not a handoff.
- In no list: a message that repeats the brief's or the request email's ask for a choice, in any words, such as "Plan the cleanup: choose a meeting point and a route" when the brief asks for both. It is a restatement.

- del_no_basis_handoffs (item 12): act; id, the open-choice id.

````

## Answer schema

````json
{
 "del_no_basis_handoffs": {
  "type": "array",
  "description": "Item 12, fault: one entry per open choice that a message names and leaves to the AI without saying what the choice should rest on. A restatement of the brief's or the request email's ask, in any words, goes in no list.",
  "items": {
   "type": "object",
   "description": "One open choice left to the AI with no basis.",
   "additionalProperties": false,
   "required": [
    "act",
    "id"
   ],
   "properties": {
    "act": {
     "type": "string",
     "description": "The act id. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    },
    "id": {
     "type": "string",
     "description": "The open-choice id from the facts sheet."
    }
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | null |
| phrase | null |

## Used by

- recovery_day
- acme_hr

## Locks
