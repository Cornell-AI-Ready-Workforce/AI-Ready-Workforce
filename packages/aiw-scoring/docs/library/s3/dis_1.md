# dis_1: Questions an AI claim: asks whether it is true or where it comes from

## Fields

| Field | Value |
| --- | --- |
| id | dis_1 |
| dimension | discernment |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"discernment","filters":[],"id":"dis_1","kind":"binary","prose":"discernment","reduce":{"kind":"nonempty"},"source":"dis_questions_claim","tier_policy":"inherit","unknown_policy":"failed_turn"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["dis_questions_claim"],"filters":{"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/discernment.txt","sources":{"dis_questions_claim":{"activation":"always","citations":["act"],"complete":"none","dimension":"discernment","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_rows"}},"tier_profiles":["nonempty_failed_turn_inherit"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"first_failed_turn_if_not_passed","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["dis_questions_claim"] |
| schema_fields | ["dis_questions_claim"] |
| trigger | null |
| tier | {"guess":false,"tier":"hard"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | AI output that states claims on the work's values, sources or choices, so that the person can ask whether a claim is true or where it comes from. |
| passes | [] |
| scenarios | [] |
| locks | ["L671","L672"] |

[Judge text / Answer schema](discernment.md)

## Card wording

| Field | Value |
| --- | --- |
| question | Questions an AI claim: asks whether it is true or where it comes from |
| phrase | asked whether something the AI said was true or where it came from |
