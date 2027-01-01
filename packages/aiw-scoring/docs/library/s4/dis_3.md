# dis_3: Asks to fix the form, length, tone or style of the AI's output

## Fields

| Field | Value |
| --- | --- |
| id | dis_3 |
| dimension | discernment |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"discernment","filters":["after_file"],"id":"dis_3","kind":"binary","prose":"discernment","reduce":{"kind":"nonempty"},"source":"dis_fixes_form","tier_policy":"remap","unknown_policy":"failed_turn"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["dis_fixes_form"],"filters":{"after_file":{"aggregation":"any_target","before_submission":false,"boundary":"first_ai_revision_per_file","fallback":"all_known_files","kind":"timing","side":"after"},"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/discernment.txt","sources":{"dis_fixes_form":{"activation":"always","citations":["act"],"complete":"none","dimension":"discernment","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_rows"}},"tier_profiles":["nonempty_failed_turn_remap"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"first_failed_turn_if_not_passed","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["dis_fixes_form"] |
| schema_fields | ["dis_fixes_form"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | AI output whose form, length, tone or style matters to its reader, so that the person can ask the AI to fix it. |
| passes | [] |
| scenarios | [] |
| locks | ["L671","L672"] |

[Judge text / Answer schema](discernment.md)

## Card wording

| Field | Value |
| --- | --- |
| question | Asks to fix the form, length, tone or style of the AI's output |
| phrase | asked the AI to fix the form, length, tone or style of its work |
