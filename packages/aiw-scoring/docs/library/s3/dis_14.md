# dis_14: Changes the content of the AI's output by hand

## Fields

| Field | Value |
| --- | --- |
| id | dis_14 |
| dimension | discernment |
| kind | binary |
| status | core |
| item | {"activation":"always","copy_markers":false,"dimension":"discernment","exclude_source":"dis_standing_wrong","id":"dis_14","key":"item","kind":"binary","reduce":{"kind":"hand_fix"},"source":"dis_unreasoned_edits","unknown_from":"dis_11","view":"raw"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":[],"filters":{"person_edit":{"allow":["person_edit","person_restore"],"kind":"actor"},"present_final_revision":{"collection":"present_final_ids","kind":"membership","prefix":"R"}},"question_source":null,"sources":{"dis_standing_wrong":{"activation":"always","citations":["act"],"complete":"none","dimension":"discernment","filters":["present_final_revision"],"kind":"fact_rows","membership":"things_and_requirements","origin":"judge","unique":true,"wire":"faults"},"dis_unreasoned_edits":{"activation":"always","citations":["act"],"complete":"none","dimension":"discernment","filters":["person_edit"],"kind":"fact_rows","membership":"things_and_requirements","origin":"judge","unique":false,"wire":"faults"}},"tier_profiles":[],"unknown":null} |
| judge_sources | ["dis_unreasoned_edits","dis_standing_wrong"] |
| schema_fields | ["dis_unreasoned_edits","dis_standing_wrong"] |
| trigger | null |
| tier | {"guess":false,"tier":"hard"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | An AI-written deliverable that the person can edit and save, so that the person can add, change or remove content by hand. |
| passes | [] |
| scenarios | [] |
| locks | ["L671","L672"] |

[Judge text / Answer schema](discernment.md)

## Card wording

| Field | Value |
| --- | --- |
| question | Changes the content of the AI's output by hand |
| phrase | changed the content of the AI's work by hand |
