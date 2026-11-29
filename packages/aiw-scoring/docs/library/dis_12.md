# dis_12: Directs a change to the content of the AI's output

## Fields

| Field | Value |
| --- | --- |
| id | dis_12 |
| dimension | discernment |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"discernment","filters":["after_file"],"id":"dis_12","kind":"binary","prose":"discernment","reduce":{"kind":"nonempty"},"source":"dis_content_changes","tier_policy":"remap","unknown_policy":"failed_turn"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["dis_content_changes"],"filters":{"after_file":{"aggregation":"any_target","before_submission":false,"boundary":"first_ai_revision_per_file","fallback":"all_known_files","kind":"timing","side":"after"},"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/discernment.txt","sources":{"dis_content_changes":{"activation":"always","citations":["act"],"complete":"none","dimension":"discernment","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_rows"}},"tier_profiles":["nonempty_failed_turn_remap"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"first_failed_turn_if_not_passed","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["dis_content_changes"] |
| schema_fields | ["dis_content_changes"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | AI output whose content, values, sources, steps or conditions the person can ask the AI to add, cut or change. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Gives a reason or directs a change (items 4 and 12)

Give one entry per act, in the first item that fits, in the order 4, 12.

Item 12. Directs a change to the content of the AI's output (dis_content_changes; File timing applies): asks the AI to add, cut or change content, a value, a source, a step or a condition, with or without a reason. A request for a thing that the output leaves out counts, also when the brief, the request email, a source or an earlier direction asks for it. A statement that the output lacks a named thing asks to add it. A request to check or compare the output goes to Diligence.
- In the list, after the AI wrote the flyer: "Add a short note on gloves to the flyer." "Take the flyer's gate hours from the park map." "The flyer has no start time."
- In no list: "Check the start time against the park map." It is a check.

- dis_questions_claim (item 1), dis_judges_part (item 2), dis_fixes_form (item 3), dis_reasoned (item 4), dis_content_changes (item 12): act, one act id per entry.

````

## Answer schema

````json
{
 "dis_content_changes": {
  "type": "array",
  "description": "Item 12: acts that direct a change to the content of the AI's output: add, cut or change content, a value, a source, a step or a condition, with or without a reason. A request for a thing that the output leaves out counts, also when the brief, the request email, a source or an earlier direction asks for it; so does a statement that the output lacks a named thing. An act that fits dis_reasoned goes there instead. A request to check or compare the output goes to Diligence. File timing applies: list an act when at least one of its message files is output that exists; otherwise it goes to Description.",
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
| question | Directs a change to the content of the AI's output |
| phrase | asked the AI to change the content of its work |

## Used by

- recovery_day
- acme_hr

## Locks
