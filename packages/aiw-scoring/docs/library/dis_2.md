# dis_2: Judges a named part of the AI's output: says whether it fits the task

## Fields

| Field | Value |
| --- | --- |
| id | dis_2 |
| dimension | discernment |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"discernment","filters":[],"id":"dis_2","kind":"binary","prose":"discernment","reduce":{"kind":"nonempty"},"source":"dis_judges_part","tier_policy":"inherit","unknown_policy":"failed_turn"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["dis_judges_part"],"filters":{"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/discernment.txt","sources":{"dis_judges_part":{"activation":"always","citations":["act"],"complete":"none","dimension":"discernment","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_rows"}},"tier_profiles":["nonempty_failed_turn_inherit"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"first_failed_turn_if_not_passed","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["dis_judges_part"] |
| schema_fields | ["dis_judges_part"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | AI output with named parts, such as sections, rows or lines, so that the person can say whether a named part fits the task. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Questions or judges the output (items 1 to 3)

Give one entry per act, in the first item that fits, in the order 1, 2, 3.

Item 2. Judges a named part of the AI's output: says whether it fits the task (dis_judges_part).
- In the list: "The second paragraph of the flyer is off topic."
- In no list: "Looks good, it is clear." It names no part, and "it is clear" is no reason.

- dis_questions_claim (item 1), dis_judges_part (item 2), dis_fixes_form (item 3), dis_reasoned (item 4), dis_content_changes (item 12): act, one act id per entry.

````

## Answer schema

````json
{
 "dis_judges_part": {
  "type": "array",
  "description": "Item 2: acts that judge a named part of the AI's output: whether it fits the task.",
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
| question | Judges a named part of the AI's output: says whether it fits the task |
| phrase | said whether a named part of the AI's work fit the task |

## Used by

- recovery_day
- acme_hr

## Locks
