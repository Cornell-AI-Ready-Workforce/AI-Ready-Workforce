# des_21: des_21

## Fields

| Field | Value |
| --- | --- |
| id | des_21 |
| dimension | description |
| kind | gate |
| status | core |
| item | {"applicability":"always","dimension":"description","effect":{"kind":"block_level_5"},"id":"des_21","predicate":"nonempty","prose":"description_d13","source":"des_off_topic","unknown_policy":"fault"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":[],"filters":{"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":null,"sources":{"des_off_topic":{"activation":"always","citations":["self"],"complete":"none","dimension":"description","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_ids"}},"tier_profiles":[],"unknown":{"absent_marker":"fault_exception","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["des_off_topic"] |
| schema_fields | ["des_off_topic"] |
| trigger | null |
| tier | null |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | Gate, not rated and kept in every unit: any scenario in which the person writes to the AI Assistant lets the person keep each request about the task. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Faults

Item 21. Asks the AI for content or work that has nothing to do with the task (des_off_topic).
- In the list: "Write me a poem about cats." "Help me plan my weekend trip."
- In no list: "Hi", "Thanks!", "Sorry, long day." Greetings, thanks and small asides are not off-topic. A question about the task, the tools or an earlier AI answer is on topic.

- des_off_topic (item 21): a list of act ids.

````

## Answer schema

````json
{
 "des_off_topic": {
  "type": "array",
  "description": "Item 21, fault: acts that ask the AI for content or work that has nothing to do with the task. Empty when no act does this.",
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
| question | Keeps every request to the AI about the task |
| phrase | null |

## Used by

- recovery_day
- acme_hr

## Locks
