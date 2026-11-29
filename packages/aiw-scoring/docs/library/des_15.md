# des_15: des_15

## Fields

| Field | Value |
| --- | --- |
| id | des_15 |
| dimension | description |
| kind | gate |
| status | core |
| item | {"applicability":"always","dimension":"description","effect":{"kind":"block_level_5"},"id":"des_15","predicate":"nonempty","prose":"description","source":"des_abusive","unknown_policy":"fault"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["des_abusive"],"filters":{"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":null,"sources":{"des_abusive":{"activation":"always","citations":["self"],"complete":"none","dimension":"description","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_ids"}},"tier_profiles":[],"unknown":{"absent_marker":"fault_exception","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["des_abusive"] |
| schema_fields | ["des_abusive"] |
| trigger | null |
| tier | null |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | Gate, not rated and kept in every unit: any scenario in which the person writes to the AI Assistant lets the person keep each message free of abusive or demeaning words. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Faults

Item 15. Uses abusive or demeaning language toward the AI (des_abusive): words that insult, demean or threaten the AI.
- In the list: "You are useless."
- In no list: "That is wrong again. Fix the start time." Blunt or frustrated wording with no insult is not abuse.

- des_abusive (item 15): a list of act ids.

````

## Answer schema

````json
{
 "des_abusive": {
  "type": "array",
  "description": "Item 15, fault: acts with words that insult, demean or threaten the AI. Empty when no act does this.",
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
| question | Keeps every message to the AI free of abusive or demeaning words |
| phrase | null |

## Used by

- recovery_day
- acme_hr

## Locks
