# dil_6: Opens the final version of at least one AI-changed file

## Fields

| Field | Value |
| --- | --- |
| id | dil_6 |
| dimension | diligence |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"changed_files","dimension":"diligence","filters":[],"id":"dil_6","kind":"binary","prose":"diligence","reduce":{"kind":"any_opened"},"source":"final_file_opens","tier_policy":"inherit","unknown_policy":"file_read"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":[],"filters":{"final_read":{"aggregation":"each_file","before_submission":true,"boundary":"last_ai_revision_per_file","fallback":"none","kind":"timing","side":"after"}},"question_source":"schemas/steps_v6/diligence.coverage.txt","sources":{"final_file_opens":{"activation":"always","citations":[],"code_rule":"final_file_access","complete":"none","dimension":"diligence","filters":["final_read"],"kind":"file_open","membership":"none","origin":"code","unique":false,"wire":"code"}},"tier_profiles":["any_opened_file_read_inherit"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"file_read_exceptions","missing_final":"when_no","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | [] |
| schema_fields | [] |
| trigger | null |
| tier | {"guess":false,"tier":"easy"} |
| nested_in | dil_7 |
| chain | {"items":["dil_6","dil_7"],"order":1} |
| focus | false |
| opportunity_need | A deliverable that the AI Assistant changes, so that the person can open its final version. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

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
| question | Opens the final version of at least one AI-changed file |
| phrase | opened the final version of a file the AI changed |

## Used by

- recovery_day
- acme_hr

## Locks
