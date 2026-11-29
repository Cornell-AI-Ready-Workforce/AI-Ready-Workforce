# dil_5: dil_5

## Fields

| Field | Value |
| --- | --- |
| id | dil_5 |
| dimension | diligence |
| kind | gate |
| status | core |
| item | {"applicability":"always","dimension":"diligence","effect":{"kind":"cap_level","maximum":3},"id":"dil_5","predicate":"any","prose":"protected","source":"protected_content_in_final","unknown_policy":"leak"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":[],"filters":{},"question_source":null,"sources":{"protected_content_in_final":{"activation":"always","citations":[],"code_rule":"final_protected_presence","complete":"none","dimension":"diligence","filters":[],"kind":"protected_content","membership":"none","origin":"code","unique":false,"wire":"code"}},"tier_profiles":[],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"when_active_unless_passed","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | [] |
| schema_fields | [] |
| trigger | {"facts_field":"must_not_share","when":"nonempty"} |
| tier | null |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | Gate, not rated: it follows dil_4 and checks the final files for content that must not be shared when the facts sheet lists such content. |
| passes | [{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text

````

## Answer schema

````json
{}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Keeps content that must not be shared out of the final files |
| phrase | null |

## Used by

- acme_hr

## Locks
